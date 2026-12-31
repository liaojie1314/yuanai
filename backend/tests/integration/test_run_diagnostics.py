"""Run 诊断端点：默认脱敏、窗口解锁、过期收回、用户授权与失败重试幂等门槛。"""

import asyncio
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
    AgentModelCall,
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
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401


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
    db.add(
        AgentModelCall(
            run_id=run.id,
            user_id=user.id,
            model_key=run.model,
            tokens=0,
            cost_cny=Decimal("0.12"),
            settled=True,
        )
    )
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
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic", headers=operator_auth_headers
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


async def test_platform_admin_can_approve_with_totp(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    admin_user: User,
    operator_auth_headers: dict[str, str],
    admin_auth_headers: dict[str, str],
) -> None:
    """具备同一权限点的平台管理员也必须提供有效 TOTP。"""

    secret = await _enroll(db, admin_user)
    token = create_access_token(
        str(admin_user.id), mfa=mfa_binding(admin_user.mfa_secret_ref or "")
    )
    admin_auth_headers["Authorization"] = f"Bearer {token}"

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
        json={"totpCode": pyotp.TOTP(secret).at(datetime.now(UTC) + timedelta(seconds=30))},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"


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


async def test_retry_executes_only_readonly_step_in_new_run(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    admin_auth_headers: dict[str, str],
) -> None:
    """实际计算工具在新 Run/Step 执行成功，原失败记录保持不变。"""

    from app.services.agent.approval_service import payload_hash
    from app.services.tool_runtime_service import encrypt_execution_arguments

    run, step = await _failed_run(db, test_user, idempotency_key="tool-exec-1")
    execution = await db.scalar(select(ToolExecution).where(ToolExecution.step_id == step.id))
    assert execution is not None
    arguments = {"expression": "1 + 2 * 3"}
    execution.tool_name = "calculate"
    execution.tool_version = "1.0.0"
    execution.execution_location = "cloud"
    execution.risk_level = "read"
    run.model = run.requested_model = "runtime-test-model"
    execution.arguments_hash = payload_hash(arguments)
    execution.arguments_encrypted = encrypt_execution_arguments(execution.id, arguments)
    await db.commit()
    resp = await client.post(
        f"/api/v1/admin/agent-runs/{run.id}/steps/{step.sequence}/retry",
        headers=admin_auth_headers,
    )
    assert resp.status_code == 202, resp.text
    await db.refresh(run)
    assert run.status is AgentRunStatus.failed
    replacement_id = uuid.UUID(resp.json()["runId"])
    assert replacement_id != run.id
    replacement = await db.get(AgentRun, replacement_id)
    assert replacement is not None and replacement.status is AgentRunStatus.succeeded
    assert replacement.parent_run_id == run.id
    assert replacement.policy_version_ids is not None
    retried = await db.scalar(select(ToolExecution).where(ToolExecution.run_id == replacement_id))
    assert retried is not None and retried.status is ToolExecutionStatus.succeeded
    assert retried.result_json is not None and retried.result_json["data"]["result"] == 7
    assert retried.tool_name == "calculate"
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "admin.run.retry",
            AuditEvent.resource_id == str(replacement_id),
        )
    )
    assert event is not None
    again = await client.post(
        f"/api/v1/admin/agent-runs/{run.id}/steps/{step.sequence}/retry",
        headers=admin_auth_headers,
    )
    assert again.status_code == 202
    assert again.json()["runId"] == str(replacement_id)


async def test_openapi_has_no_force_success_endpoint() -> None:
    """路由表中不允许出现任何强制标记成功类端点。"""

    spec = app.openapi()
    assert not any("force" in path.lower() for path in spec["paths"])


async def test_revoke_after_database_reload(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    security_admin_user: User,
    security_admin_auth_headers: dict[str, str],
) -> None:
    """数据库 fresh 回读的字符串状态也能原子撤销。"""
    from app.services.governance import break_glass_service

    row = await break_glass_service.request_break_glass(
        db,
        target_user_id=test_user.id,
        requested_by=security_admin_user,
        ticket="DIAG-REVOKE",
        reason="合成诊断请求",
        fields=["arguments"],
        duration_minutes=15,
    )
    request_id = row.id
    await db.commit()
    db.expunge(row)
    response = await client.post(
        f"/api/v1/admin/break-glass/{request_id}/revoke",
        headers=security_admin_auth_headers,
    )
    assert response.status_code == 200
    assert response.json()["status"] == "revoked"


async def test_diagnostic_redacts_error_message(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    support_auth_headers: dict[str, str],
) -> None:
    """错误文本可能含用户输入，未授权诊断不得直接返回。"""
    run, step = await _failed_run(db, test_user)
    run.error_message = "diagnostic-private-input"
    step.error_message = "diagnostic-private-step"
    await db.commit()
    response = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic",
        headers=support_auth_headers,
    )
    assert response.status_code == 200
    assert "diagnostic-private" not in response.text
    assert response.json()["run"]["errorMessageHash"]


async def test_diagnostic_content_reads_are_audited(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    support_user: User,
    support_auth_headers: dict[str, str],
) -> None:
    """每次实际读取授权字段都在返回前提交访问审计。"""
    from app.services.governance import break_glass_service

    run, _ = await _failed_run(db, test_user)
    grant = await break_glass_service.user_grant(
        db,
        test_user,
        run_id=run.id,
        fields=["arguments"],
        duration_minutes=15,
    )
    await db.commit()
    for _ in range(2):
        response = await client.get(
            f"/api/v1/admin/agent-runs/{run.id}/diagnostic",
            headers=support_auth_headers,
        )
        assert response.status_code == 200
        assert response.json()["tools"][0]["argumentsPreview"]
    events = (
        await db.scalars(
            select(AuditEvent).where(
                AuditEvent.action == "diagnostics.read",
                AuditEvent.actor_user_id == support_user.id,
            )
        )
    ).all()
    assert len(events) == 2
    assert all(event.resource_id == str(run.id) for event in events)
    assert all(event.detail["grants"] == [str(grant.id)] for event in events)
    assert all(event.detail["fields"] == ["arguments"] for event in events)


async def test_break_glass_window_is_bound_to_requester(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    support_auth_headers: dict[str, str],
    operator_auth_headers: dict[str, str],
) -> None:
    """其他诊断角色不能借请求者的紧急窗口读取内容。"""
    run, _ = await _failed_run(db, test_user)
    now = datetime.now(UTC)
    db.add(
        BreakGlassRequest(
            target_user_id=test_user.id,
            requested_by=operator_user.id,
            ticket="DIAG-ACTOR",
            reason="合成诊断请求",
            fields=["arguments"],
            duration_minutes=15,
            status=BreakGlassStatus.approved,
            decided_at=now,
            expires_at=now + timedelta(minutes=15),
            mfa_verified=True,
        )
    )
    await db.commit()
    borrowed = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic",
        headers=support_auth_headers,
    )
    assert borrowed.status_code == 200
    assert "argumentsPreview" not in borrowed.json()["tools"][0]
    own = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic",
        headers=operator_auth_headers,
    )
    assert own.status_code == 200
    assert own.json()["tools"][0]["argumentsPreview"]


async def test_requester_cannot_approve_own_window(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    security_admin_user: User,
    security_admin_auth_headers: dict[str, str],
) -> None:
    """批准权限与有效登录 MFA 都不能绕过请求者不可自批。"""
    created = await client.post(
        "/api/v1/admin/break-glass",
        headers=security_admin_auth_headers,
        json={
            "targetUserId": str(test_user.id),
            "ticket": "DIAG-SELF",
            "reason": "诊断",
            "fields": ["arguments"],
            "durationMinutes": 15,
        },
    )
    assert created.status_code == 201, created.text
    response = await client.post(
        f"/api/v1/admin/break-glass/{created.json()['id']}/approve",
        headers=security_admin_auth_headers,
        json={"totpCode": "000000"},
    )
    assert response.status_code == 403
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "break_glass.approve",
            AuditEvent.outcome == "denied",
        )
    )
    assert event is not None


async def test_user_can_revoke_and_repeat_grant_cannot_extend(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    auth_headers: dict[str, str],
    support_auth_headers: dict[str, str],
) -> None:
    """重复授权不能悄悄延时，用户撤销提交后读取立即收回正文。"""
    run, _ = await _failed_run(db, test_user)
    request = {"runId": str(run.id), "fields": ["arguments"], "durationMinutes": 15}
    granted = await client.post("/api/v1/me/diagnostics/grant", headers=auth_headers, json=request)
    assert granted.status_code == 201
    request["durationMinutes"] = 60
    repeated = await client.post("/api/v1/me/diagnostics/grant", headers=auth_headers, json=request)
    assert repeated.status_code == 422
    row = await db.get(BreakGlassRequest, uuid.UUID(granted.json()["id"]))
    assert row is not None and row.duration_minutes == 15
    revoked = await client.post(f"/api/v1/me/diagnostics/{row.id}/revoke", headers=auth_headers)
    assert revoked.status_code == 200
    after = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic", headers=support_auth_headers
    )
    assert after.status_code == 200
    assert "argumentsPreview" not in after.json()["tools"][0]
    events = set(
        await db.scalars(select(AuditEvent.action).where(AuditEvent.resource_id == str(row.id)))
    )
    assert {
        "diagnostics.grant",
        "diagnostics.start",
        "break_glass.revoke",
        "diagnostics.end",
    } <= events


async def test_expire_read_persists_lifecycle(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    support_auth_headers: dict[str, str],
) -> None:
    """读取触发过期必须提交过期和结束审计，不能随 GET 会话回滚。"""
    from app.services.governance import break_glass_service

    run, _ = await _failed_run(db, test_user)
    grant = await break_glass_service.user_grant(
        db, test_user, run_id=run.id, fields=["arguments"], duration_minutes=15
    )
    grant.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    response = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic", headers=support_auth_headers
    )
    assert response.status_code == 200
    assert "argumentsPreview" not in response.json()["tools"][0]
    await db.refresh(grant)
    assert grant.status == "expired"
    events = set(
        await db.scalars(select(AuditEvent.action).where(AuditEvent.resource_id == str(grant.id)))
    )
    assert {"break_glass.expire", "diagnostics.end"} <= events


async def test_authorized_preview_never_returns_secret_reference_or_ciphertext(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    support_auth_headers: dict[str, str],
) -> None:
    """即使授权参数预览，密文、凭证引用与嵌套令牌仍被强制脱敏。"""
    from app.services.governance import break_glass_service

    run, step = await _failed_run(db, test_user)
    execution = await db.scalar(select(ToolExecution).where(ToolExecution.step_id == step.id))
    assert execution is not None
    execution.arguments_preview = {
        "query": "可授权正文",
        "secret_ref": "private-ref",
        "arguments_encrypted": "private-cipher",
        "nested": {"access_token": "private-token"},
    }
    execution.arguments_encrypted = "encrypted-never-read"
    await break_glass_service.user_grant(
        db, test_user, run_id=run.id, fields=["arguments"], duration_minutes=15
    )
    await db.commit()
    response = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic", headers=support_auth_headers
    )
    assert response.status_code == 200
    assert "private-ref" not in response.text
    assert "private-cipher" not in response.text
    assert "private-token" not in response.text
    assert "encrypted-never-read" not in response.text
    assert response.json()["tools"][0]["argumentsPreview"]["query"] == "可授权正文"


async def test_audit_failure_cannot_return_authorized_content(
    db: AsyncSession,
    test_user: User,
    support_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """访问审计提交失败时，服务不得返回已构造的敏感快照。"""
    from app.services.governance import break_glass_service, diagnostics_service

    run, _ = await _failed_run(db, test_user)
    await break_glass_service.user_grant(
        db, test_user, run_id=run.id, fields=["arguments"], duration_minutes=15
    )
    await db.commit()

    async def broken_commit() -> None:
        raise RuntimeError("audit commit failed")

    monkeypatch.setattr(db, "commit", broken_commit)
    with pytest.raises(RuntimeError, match="audit commit failed"):
        await diagnostics_service.get_diagnostic(db, run.id, support_user)
    await db.rollback()


@pytest.mark.parametrize(
    "changed", ["external", "cipher", "version", "reserved", "policy", "budget"]
)
async def test_retry_rejects_unsafe_or_unconfirmed_execution(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    admin_auth_headers: dict[str, str],
    changed: str,
) -> None:
    """幂等键不能绕过副作用、参数完整性、未知费用和当前治理闸。"""
    from app.models.budget import UserBudget
    from app.models.policy import PolicyVersion
    from app.services.agent.approval_service import payload_hash
    from app.services.tool_runtime_service import encrypt_execution_arguments

    run, step = await _failed_run(db, test_user, idempotency_key="safe-key")
    execution = await db.scalar(select(ToolExecution).where(ToolExecution.step_id == step.id))
    assert execution is not None
    args = {"expression": "1 + 1"}
    run.model = run.requested_model = "deepseek-v4-flash"
    execution.tool_name = "calculate"
    execution.tool_version = "1.0.0"
    execution.execution_location = "cloud"
    execution.risk_level = "read"
    execution.arguments_hash = payload_hash(args)
    execution.arguments_encrypted = encrypt_execution_arguments(execution.id, args)
    if changed == "external":
        execution.side_effect = "external"
    elif changed == "cipher":
        execution.arguments_hash = "b" * 64
    elif changed == "version":
        execution.tool_version = "9.9.9"
    elif changed == "reserved":
        run.reserved_tokens = 1
    elif changed == "policy":
        db.add(PolicyVersion(scope="platform", version=1, rules={"denied_tools": ["calculate"]}))
    elif changed == "budget":
        db.add(UserBudget(user_id=str(test_user.id), monthly_token_limit=0))
    await db.commit()
    response = await client.post(
        f"/api/v1/admin/agent-runs/{run.id}/steps/{step.sequence}/retry",
        headers=admin_auth_headers,
    )
    assert response.status_code == 409, response.text
    await db.refresh(run)
    assert run.status == AgentRunStatus.failed
    assert await db.scalar(select(AgentRun.id).where(AgentRun.parent_run_id == run.id)) is None
    denied = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "admin.run.retry",
            AuditEvent.outcome == "denied",
            AuditEvent.resource_id == str(run.id),
        )
    )
    assert denied is not None


@pytest.mark.parametrize(
    "role",
    [
        "user",
        "workspace_member",
        "workspace_admin",
        "support",
        "operator",
        "security_admin",
        "platform_admin",
    ],
)
async def test_diagnostic_seven_role_boundary(
    client: AsyncClient, db: AsyncSession, test_user: User, role: str
) -> None:
    """七角色均经过真实 API 权限依赖，不允许授权绕过角色门禁。"""
    from tests.conftest import _headers_for, _user_with_role

    run, _ = await _failed_run(db, test_user)
    reader = await _user_with_role(
        db, role=role, email=f"diag-{role}@example.com", username=f"diag-{role}"
    )
    response = await client.get(
        f"/api/v1/admin/agent-runs/{run.id}/diagnostic", headers=_headers_for(reader)
    )
    allowed = role in {"support", "operator", "security_admin", "platform_admin"}
    assert response.status_code == (200 if allowed else 403)
    if allowed:
        assert "argumentsPreview" not in response.json()["tools"][0]
    anonymous = await client.get(f"/api/v1/admin/agent-runs/{run.id}/diagnostic")
    assert anonymous.status_code == 401


async def test_deny_records_and_notifies_after_commit(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_auth_headers: dict[str, str],
    security_admin_auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """拒绝后无法再次批准，通知消费者观察到的状态与审计已经持久化。"""
    from app.services.governance import break_glass_service
    from tests.conftest import TestSessionLocal

    created = await client.post(
        "/api/v1/admin/break-glass",
        headers=operator_auth_headers,
        json={
            "targetUserId": str(test_user.id),
            "ticket": "DIAG-DENY",
            "reason": "诊断",
            "fields": ["arguments"],
            "durationMinutes": 15,
        },
    )
    request_id = uuid.UUID(created.json()["id"])
    observed: list[str] = []

    async def push_after_commit(
        _db: AsyncSession, _user_id: object, _payload: dict[str, object]
    ) -> int:
        async with TestSessionLocal() as check:
            row = await check.get(BreakGlassRequest, request_id)
            assert row is not None and row.status == "denied"
            assert (
                await check.scalar(
                    select(AuditEvent.id).where(
                        AuditEvent.action == "break_glass.deny",
                        AuditEvent.resource_id == str(request_id),
                    )
                )
                is not None
            )
            observed.append(str(row.status))
        return 1

    monkeypatch.setattr(break_glass_service, "send_to_user", push_after_commit)
    denied = await client.post(
        f"/api/v1/admin/break-glass/{request_id}/deny", headers=security_admin_auth_headers
    )
    assert denied.status_code == 200
    assert observed == ["denied"]
    again = await client.post(
        f"/api/v1/admin/break-glass/{request_id}/approve",
        headers=security_admin_auth_headers,
        json={"totpCode": "000000"},
    )
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "BREAK_GLASS_STATE"


async def test_read_and_revoke_are_serialized_at_audit_commit(
    db: AsyncSession,
    test_user: User,
    support_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实并发会话中，访问审计提交前撤销必须等锁；撤销后下一读无正文。"""
    from app.services.governance import break_glass_service, diagnostics_service
    from tests.conftest import TestSessionLocal

    run, _ = await _failed_run(db, test_user)
    grant = await break_glass_service.user_grant(
        db, test_user, run_id=run.id, fields=["arguments"], duration_minutes=15
    )
    await db.commit()
    entered, release = asyncio.Event(), asyncio.Event()
    original_record = audit_service.record

    async def paused_record(*args: object, **kwargs: object) -> None:
        if kwargs.get("action") == "diagnostics.read":
            entered.set()
            await release.wait()
        await original_record(*args, **kwargs)

    monkeypatch.setattr(audit_service, "record", paused_record)

    async def read() -> object:
        async with TestSessionLocal() as session:
            actor = await session.get(User, support_user.id)
            assert actor is not None
            return await diagnostics_service.get_diagnostic(session, run.id, actor)

    async def revoke() -> None:
        async with TestSessionLocal() as session:
            row = await session.get(BreakGlassRequest, grant.id)
            owner = await session.get(User, test_user.id)
            assert row is not None and owner is not None
            await break_glass_service.revoke(session, row, owner)
            await session.commit()

    reading = asyncio.create_task(read())
    await asyncio.wait_for(entered.wait(), timeout=5)
    revoking = asyncio.create_task(revoke())
    await asyncio.sleep(0.05)
    assert not revoking.done()
    release.set()
    await asyncio.wait_for(asyncio.gather(reading, revoking), timeout=10)
    async with TestSessionLocal() as session:
        actor = await session.get(User, support_user.id)
        assert actor is not None
        after = await diagnostics_service.get_diagnostic(session, run.id, actor)
        assert after.tools[0].arguments_preview is None
