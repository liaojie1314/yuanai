"""通用可用性限流与独立持久化拒绝证据。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.redis import redis_client
from app.models.safety_event import SafetySeverity
from app.models.user import User
from app.services.governance import audit_service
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
    actor: User | None = None,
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
        # 独立事务保存拒绝证据，HTTP 异常导致外层回滚时仍可追踪。
        async with async_sessionmaker(db.bind, expire_on_commit=False)() as evidence:
            await record_safety_event(
                evidence,
                kind="rate_limited",
                severity=SafetySeverity.info,
                user_id=actor.id if actor else None,
                tenant_id=actor.tenant_id if actor else None,
                subject_type="surface",
                subject_id=surface,
                detail={"limit": limit_per_minute},
            )
            await evidence.commit()
        await audit_service.record_outside_transaction(
            db,
            action="governance.rate_limited",
            actor=actor,
            resource_type="surface",
            resource_id=surface,
            outcome="denied",
            detail={"limit": limit_per_minute},
        )
        raise RateLimitExceededError(surface)


__all__ = ["RateLimitExceededError", "enforce"]
