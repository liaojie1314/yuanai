"""共享限流：自然分钟桶（抽自 WebhookGuard 语义，phase-8 §9.2 四面限流）。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis_client
from app.models.safety_event import SafetySeverity
from app.services.governance.flag_service import record_safety_event
from app.services.governance.gov_metrics import GOV_RATE_LIMITED_TOTAL


def _minute_bucket(now: datetime | None = None) -> str:
    """返回自然分钟标识（UTC）。"""

    moment = now or datetime.now(UTC)
    return moment.strftime("%Y%m%d%H%M")


class RateLimitExceededError(Exception):
    """超出每分钟限额。"""

    def __init__(self, surface: str) -> None:
        super().__init__(f"rate limit exceeded: {surface}")
        self.surface = surface


async def enforce(
    db: AsyncSession,
    *,
    surface: str,
    identity: str,
    limit_per_minute: int,
) -> None:
    """按 (surface, identity) 的分钟桶限流；超限抛 RateLimitExceededError。

    Redis 不可用时放行（fail open）——限流是可用性保护而非安全边界；
    Webhook 侧的 fail closed 语义仍由 WebhookGuard 自身承担，不经此函数。
    """

    key = f"gov:rate:{surface}:{identity}:{_minute_bucket()}"
    try:
        count = await redis_client.incr(key)
        if count == 1:
            await redis_client.expire(key, 60)
    except Exception:  # noqa: BLE001 - Redis 故障不阻断主流程
        return
    if count > limit_per_minute:
        GOV_RATE_LIMITED_TOTAL.inc(surface=surface)
        await record_safety_event(
            db,
            kind="rate_limited",
            severity=SafetySeverity.info,
            subject_type="surface",
            subject_id=surface,
            detail={"identity": identity, "limit": limit_per_minute},
        )
        raise RateLimitExceededError(surface)


__all__ = ["RateLimitExceededError", "enforce"]
