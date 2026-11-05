"""Run 诊断端点：默认脱敏、窗口解锁、过期收回、用户授权与失败重试幂等门槛。"""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pyotp
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token, mfa_binding
from app.main import app
from app.models.agent_run import (
    AgentEvent,
    AgentRun,
    AgentRunStatus,
    AgentStep,
    AgentStepKind,
    AgentStepStatus,
)
from app.models.assistant import Assistant
from app.models.audit import AuditEvent
from app.models.break_glass import BreakGlassRequest, BreakGlassStatus
from app.models.tool_runtime import ToolExecution, ToolExecutionStatus
from app.models.user import User
from app.services.governance import audit_service, mfa_service


class _FakeRedis:
    """带状态的防重放存储替身。"""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def eval(self, script: str, count: int, key: str, value: int | None = None) -> int:
        """单个事件循环步骤内原子比较并推进时间片。"""
        if "INCR" in script:
            attempts = int(self.values.get(key, "0")) + 1
            self.values[key] = str(attempts)
            return attempts
        assert value is not None
        if key in self.values and int(self.values[key]) >= value:
            return 0
        self.values[key] = str(value)
        return 1

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def set(self, key: str, value: object) -> None:
        self.values[key] = str(value)


_MFA_TEST_KEY = "test-secret-store-key-for-mfa-only"


@pytest.fixture(autouse=True)
def mfa_secret_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试主密钥 + 把密文库指到测试库（默认 factory 连的是开发库，会跨 loop 复用连接）。"""

    from app.core.config import settings
    from app.services.secret_store import DatabaseSecretStore, TenantSecretStore
    from tests.conftest import TestSessionLocal

    monkeypatch.setattr(settings, "secret_store_encryption_key", _MFA_TEST_KEY)

    async def _test_store(user: object) -> TenantSecretStore:
        return TenantSecretStore(
            database_store=DatabaseSecretStore(session_factory=TestSessionLocal)
        )

    monkeypatch.setattr(mfa_service, "_store", _test_store)


@pytest.fixture(autouse=True)
def mfa_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    fake = _FakeRedis()
    monkeypatch.setattr(mfa_service, "redis_client", fake)
    return fake


async def _enroll(db: AsyncSession, user: User) -> str:
    """为用户绑定 MFA 并返回 TOTP 密钥。"""

    user.mfa_enabled = False
    user.mfa_secret_ref = None
    await db.commit()
    secret, _uri = await mfa_service.begin_enrollment(db, user)
    code = pyotp.TOTP(secret).now()
    await mfa_service.verify_and_enable(db, user, code)
    await db.refresh(user)
    return secret


async def _failed_run(
    db: AsyncSession, user: User, *, idempotency_key: str | None = None
) -> tuple[AgentRun, AgentStep]:
    """构造一个 failed 状态的 Run：含一条 tool 步骤、一次工具执行与一个事件。"""

    assistant = Assistant(
        user_id=user.id, tenant_id=user.tenant_id, name="diag", default_model="gpt-4o"
    )
    db.add(assistant)
    await db.flush()
    run = AgentRun(
        user_id=user.id,
        tenant_id=user.tenant_id,
        assistant_id=assistant.id,
        goal="诊断样例",
        model="gpt-4o",
        requested_model="gpt-4o",
        status=AgentRunStatus.failed,
        estimated_cost_cny=Decimal("0.12"),
        error_code="TOOL_FAILED",
    )
    db.add(run)
    await db.flush()
    step = AgentStep(
        run_id=run.id,
        sequence=1,
        kind=AgentStepKind.tool,
        status=AgentStepStatus.failed,
        error_code="TOOL_FAILED",
    )
    db.add(step)
    await db.flush()
    execution = ToolExecution(
        user_id=user.id,
        tenant_id=user.tenant_id,
        run_id=run.id,
        step_id=step.id,
        tool_name="search_web",
        execution_location="server",
        risk_level="low",
        arguments_preview={"query": "机密关键字"},
        arguments_hash="a" * 64,
        idempotency_key=idempotency_key,
        status=ToolExecutionStatus.failed,
    )
    db.add(execution)
    db.add(AgentEvent(run_id=run.id, sequence=1, event_type="run_started", payload={}))
    await db.commit()
    return run, step


async def test_diagnostic_without_window_is_hash_only(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    support_auth_headers: dict[str, str],
) -> None:
    """无任何窗口时 support 只能看到哈希与摘要，没有任何参数正文。"""

    run, _step = await _failed_run(db, test_user)
    resp = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic", headers=support_auth_headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["run"]["id"] == str(run.id)
    assert body["run"]["model"] == "gpt-4o"
    assert body["run"]["requestedModel"] == "gpt-4o"
    assert body["run"]["estimatedCostCny"] == pytest.approx(0.12)
    assert body["timeline"][0]["eventType"] == "run_started"
    assert body["steps"][0]["sequence"] == 1
    tool = body["tools"][0]
    assert tool["toolName"] == "search_web"
    assert tool["argumentsHash"] == "a" * 64
    assert "argumentsPreview" not in tool
    assert '"content"' not in resp.text
    assert '"secret"' not in resp.text


async def test_break_glass_window_unlocks_declared_fields(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    security_admin_user: User,
    operator_auth_headers: dict[str, str],
    security_admin_auth_headers: dict[str, str],
) -> None:
    """break-glass 批准后且字段在清单内，诊断端点才给出脱敏参数预览。"""

    run, _step = await _failed_run(db, test_user)
    created = await client.post(
        "/api/v1/admin/break-glass",
        headers=operator_auth_headers,
        json={
            "targetUserId": str(test_user.id),
            "ticket": "INC-9",
            "reason": "排查失败 Run",
            "fields": ["arguments"],
            "durationMinutes": 30,
        },
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]

    before = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic", headers=security_admin_auth_headers
    )
    assert "argumentsPreview" not in before.json()["tools"][0]

    secret = await _enroll(db, security_admin_user)
    proof = mfa_binding(security_admin_user.mfa_secret_ref or "")
    access_token = create_access_token(str(security_admin_user.id), mfa=proof)
    security_admin_auth_headers["Authorization"] = f"Bearer {access_token}"
    approved = await client.post(
        f"/api/v1/admin/break-glass/{request_id}/approve",
        headers=security_admin_auth_headers,
        json={"totpCode": pyotp.TOTP(secret).at(datetime.now(UTC) + timedelta(seconds=30))},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    after = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic", headers=security_admin_auth_headers
    )
    assert after.status_code == 200, after.text
    assert after.json()["tools"][0]["argumentsPreview"] == {"query": "机密关键字"}

    events = (
        (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.resource_type == "break_glass_request",
                    AuditEvent.resource_id == request_id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert {e.action for e in events} >= {"break_glass.request", "break_glass.approve"}
    assert await audit_service.verify_chain(db) is True


async def test_approve_rejects_non_security_admin(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    admin_user: User,
    operator_auth_headers: dict[str, str],
    admin_auth_headers: dict[str, str],
) -> None:
    """platform_admin 有批准权限点但角色不是 security_admin，返回 403。"""

    created = await client.post(
        "/api/v1/admin/break-glass",
        headers=operator_auth_headers,
        json={
            "targetUserId": str(test_user.id),
            "ticket": "INC-10",
            "reason": "排查",
            "fields": ["arguments"],
            "durationMinutes": 30,
        },
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    approved = await client.post(
        f"/api/v1/admin/break-glass/{request_id}/approve",
        headers=admin_auth_headers,
        json={"totpCode": "000000"},
    )
    assert approved.status_code == 403
    assert approved.json()["detail"]["code"] == "BREAK_GLASS_FORBIDDEN"


async def test_approve_rejects_bad_totp(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    security_admin_user: User,
    operator_auth_headers: dict[str, str],
    security_admin_auth_headers: dict[str, str],
) -> None:
    """security_admin 携带错误 TOTP 码时返回 409，窗口不开。"""

    await _enroll(db, security_admin_user)
    proof = mfa_binding(security_admin_user.mfa_secret_ref or "")
    access_token = create_access_token(str(security_admin_user.id), mfa=proof)
    security_admin_auth_headers["Authorization"] = f"Bearer {access_token}"
    created = await client.post(
        "/api/v1/admin/break-glass",
        headers=operator_auth_headers,
        json={
            "targetUserId": str(test_user.id),
            "ticket": "INC-11",
            "reason": "排查",
            "fields": ["arguments"],
            "durationMinutes": 30,
        },
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    approved = await client.post(
        f"/api/v1/admin/break-glass/{request_id}/approve",
        headers=security_admin_auth_headers,
        json={"totpCode": "000000"},
    )
    assert approved.status_code == 409
    assert approved.json()["detail"]["code"] == "MFA_CODE_INVALID"
    row = await db.scalar(
        select(BreakGlassRequest).where(BreakGlassRequest.id == uuid.UUID(request_id))
    )
    # status 列为 String(16)，回读是原始字符串，按值断言
    assert row is not None and row.status == BreakGlassStatus.pending.value


async def test_expired_window_loses_arguments(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    admin_user: User,
    support_auth_headers: dict[str, str],
) -> None:
    """窗口过期后诊断端点立即收回参数正文。"""

    run, _step = await _failed_run(db, test_user)
    now = datetime.now(UTC)
    db.add(
        BreakGlassRequest(
            target_user_id=test_user.id,
            requested_by=admin_user.id,
            ticket="INC-12",
            reason="排查",
            fields=["arguments"],
            duration_minutes=30,
            status=BreakGlassStatus.approved,
            approved_by=admin_user.id,
            decided_at=now - timedelta(hours=2),
            expires_at=now - timedelta(hours=1),
            mfa_verified=True,
        )
    )
    await db.commit()
    resp = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic", headers=support_auth_headers
    )
    assert resp.status_code == 200
    assert "argumentsPreview" not in resp.json()["tools"][0]


async def test_user_grant_equivalent_and_single_run(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    auth_headers: dict[str, str],
    support_auth_headers: dict[str, str],
) -> None:
    """用户主动授权与 break-glass 同一消费出口，且一次只授权一个 Run。"""

    run, _step = await _failed_run(db, test_user)
    other_run, _other_step = await _failed_run(db, test_user)
    granted = await client.post(
        "/api/v1/me/diagnostics/grant",
        headers=auth_headers,
        json={"runId": str(run.id), "fields": ["arguments"], "durationMinutes": 15},
    )
    assert granted.status_code == 201, granted.text
    assert granted.json()["status"] == "approved"
    assert granted.json()["ticket"] == "user-grant"

    unlocked = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic", headers=support_auth_headers
    )
    assert unlocked.status_code == 200
    assert unlocked.json()["tools"][0]["argumentsPreview"] == {"query": "机密关键字"}
    still_locked = await client.get(
        f"/api/v1/admin/agent-runs/{other_run.id}/diagnostic", headers=support_auth_headers
    )
    assert "argumentsPreview" not in still_locked.json()["tools"][0]


async def test_user_grant_rejects_foreign_run(
    client: AsyncClient,
    db: AsyncSession,
    admin_user: User,
    auth_headers: dict[str, str],
) -> None:
    """不能替别人的 Run 发起诊断授权。"""

    run, _step = await _failed_run(db, admin_user)
    granted = await client.post(
        "/api/v1/me/diagnostics/grant",
        headers=auth_headers,
        json={"runId": str(run.id), "fields": ["arguments"], "durationMinutes": 15},
    )
    assert granted.status_code == 404


async def test_retry_without_idempotency_key_conflict(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    admin_auth_headers: dict[str, str],
) -> None:
    """失败 Run 的工具执行没有幂等键时拒绝重试。"""

    run, step = await _failed_run(db, test_user, idempotency_key=None)
    resp = await client.post(
        f"/api/v1/admin/agent-runs/{run.id}/steps/{step.sequence}/retry",
        headers=admin_auth_headers,
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "RETRY_NOT_IDEMPOTENT"
    await db.refresh(run)
    assert run.status is AgentRunStatus.failed


async def test_retry_with_idempotency_key_requeues(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    admin_auth_headers: dict[str, str],
) -> None:
    """有幂等键的失败 Run 重试后回到 queued 并写审计。"""

    run, step = await _failed_run(db, test_user, idempotency_key="tool-exec-1")
    resp = await client.post(
        f"/api/v1/admin/agent-runs/{run.id}/steps/{step.sequence}/retry",
        headers=admin_auth_headers,
    )
    assert resp.status_code == 202, resp.text
    await db.refresh(run)
    assert run.status is AgentRunStatus.queued
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "admin.run.retry",
            AuditEvent.resource_id == str(run.id),
        )
    )
    assert event is not None


async def test_openapi_has_no_force_success_endpoint() -> None:
    """路由表中不允许出现任何强制标记成功类端点。"""

    spec = app.openapi()
    assert not any("force" in path.lower() for path in spec["paths"])
