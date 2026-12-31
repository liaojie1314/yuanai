"""公共入口限流必须在真实数据库中保留拒绝证据。"""

from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditEvent
from app.models.safety_event import SafetyEvent
from app.services import rate_limit


@pytest.mark.parametrize(
    ("method", "path", "surface"),
    [
        ("GET", "/api/v1/chat/conversations", "api"),
        ("POST", "/api/v1/chat/stream", "chat.send"),
        ("GET", "/api/v1/agent/runs/00000000-0000-0000-0000-000000000001/stream", "sse"),
        ("PUT", "/api/v1/admin/feature-flags/test.limit", "admin.write"),
    ],
)
async def test_entry_limits_persist_after_http_429(
    client: AsyncClient,
    db: AsyncSession,
    admin_auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
    surface: str,
) -> None:
    """真实 HTTP 429 后安全事件和审计仍存在，不依赖失败请求提交。"""

    async def count(key: str) -> int:
        return 100_000 if key.startswith(f"gov:rate:{surface}:") else 1

    monkeypatch.setattr(rate_limit.redis_client, "incr", count)
    monkeypatch.setattr(rate_limit.redis_client, "expire", AsyncMock(return_value=True))
    response = await client.request(method, path, headers=admin_auth_headers, json={})
    assert response.status_code == 429, response.text
    assert response.json()["detail"]["code"] == "RATE_LIMITED"
    await db.rollback()
    assert (
        await db.scalar(
            select(func.count())
            .select_from(SafetyEvent)
            .where(
                SafetyEvent.kind == "rate_limited",
                SafetyEvent.subject_id == surface,
            )
        )
        == 1
    )
    assert (
        await db.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(
                AuditEvent.action == "governance.rate_limited",
                AuditEvent.resource_id == surface,
            )
        )
        == 1
    )


async def test_general_limit_redis_outage_preserves_fail_open(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """通用可用性限流的 Redis 故障不改变独立 MFA 验证合同。"""
    monkeypatch.setattr(rate_limit.redis_client, "incr", AsyncMock(side_effect=OSError()))
    response = await client.get("/api/v1/chat/conversations", headers=auth_headers)
    assert response.status_code == 200
