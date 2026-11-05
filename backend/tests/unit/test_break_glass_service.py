"""break-glass 服务：请求、TOTP 批准、撤销、过期与用户主动授权。"""

import uuid
from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditEvent
from app.models.break_glass import BreakGlassRequest, BreakGlassStatus
from app.models.safety_event import SafetyEvent
from app.models.user import User
from app.services.governance import break_glass_service, mfa_service
from app.services.governance.mfa_service import MfaError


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
    """为用户绑定 MFA 并返回 TOTP 密钥（测试内直接持有明文密钥生成验证码）。"""

    user.mfa_enabled = False
    user.mfa_secret_ref = None
    await db.commit()
    secret, _uri = await mfa_service.begin_enrollment(db, user)
    code = pyotp.TOTP(secret).now()
    await mfa_service.verify_and_enable(db, user, code)
    await db.refresh(user)
    return secret


async def _request(
    db: AsyncSession,
    target: User,
    requester: User,
    *,
    fields: list[str] | None = None,
) -> BreakGlassRequest:
    """发起一条标准 break-glass 请求（默认只放开 arguments 字段）。"""

    return await break_glass_service.request_break_glass(
        db,
        target_user_id=target.id,
        requested_by=requester,
        ticket="INC-1234",
        reason="排查失败 Run",
        fields=fields if fields is not None else ["arguments"],
        duration_minutes=30,
    )


async def _owned_run(db: AsyncSession, user: User) -> uuid.UUID:
    """创建真实自有运行，授权服务不接受凭空生成的标识。"""
    from app.models.agent_run import AgentRun
    from app.models.assistant import Assistant

    assistant = Assistant(
        user_id=user.id,
        tenant_id=user.tenant_id,
        name="diagnostics",
        default_model="deepseek-v4-flash",
    )
    db.add(assistant)
    await db.flush()
    run = AgentRun(
        user_id=user.id,
        tenant_id=user.tenant_id,
        assistant_id=assistant.id,
        model="deepseek-v4-flash",
        goal="诊断测试",
    )
    db.add(run)
    await db.flush()
    return run.id


async def test_request_creates_pending_with_audit(
    db: AsyncSession, test_user: User, operator_user: User
) -> None:
    """发起请求落 pending 行并写 break_glass.request 审计。"""

    req = await _request(db, test_user, operator_user)
    await db.commit()
    assert req.status is BreakGlassStatus.pending
    assert req.ticket == "INC-1234"
    assert req.target_user_id == test_user.id
    assert req.requested_by == operator_user.id
    assert req.fields == ["arguments"]
    assert req.duration_minutes == 30
    assert req.expires_at is None
    assert req.mfa_verified is False
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "break_glass.request",
            AuditEvent.resource_id == str(req.id),
        )
    )
    assert event is not None
    assert event.actor_user_id == operator_user.id


async def test_request_rejects_unknown_field(
    db: AsyncSession, test_user: User, operator_user: User
) -> None:
    """字段清单之外的诊断字段一律拒绝，不允许借窗口带出未定义内容。"""

    with pytest.raises(break_glass_service.BreakGlassError):
        await _request(db, test_user, operator_user, fields=["content"])


async def test_approve_rejects_operator(
    db: AsyncSession, test_user: User, operator_user: User, admin_user: User
) -> None:
    """运营角色没有批准权限，服务调用也不能绕过权限点。"""

    req = await _request(db, test_user, operator_user)
    await db.commit()
    with pytest.raises(break_glass_service.BreakGlassError) as exc:
        await break_glass_service.approve(db, req, operator_user, "000000")
    assert exc.value.code == "BREAK_GLASS_FORBIDDEN"
    assert req.status is BreakGlassStatus.pending
    assert req.approved_by is None


async def test_approve_bad_totp_keeps_pending(
    db: AsyncSession, test_user: User, operator_user: User, security_admin_user: User
) -> None:
    """TOTP 码错误时批准失败，请求保持 pending。"""

    await _enroll(db, security_admin_user)
    req = await _request(db, test_user, operator_user)
    await db.commit()
    with pytest.raises(MfaError):
        await break_glass_service.approve(db, req, security_admin_user, "000000")
    assert req.status is BreakGlassStatus.pending
    assert req.mfa_verified is False
    assert req.expires_at is None


async def test_approve_success_opens_window(
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    security_admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """有效 TOTP 批准后窗口生效、写审计与安全事件，并尽力通知目标用户。"""

    secret = await _enroll(db, security_admin_user)
    req = await _request(db, test_user, operator_user)
    await db.commit()
    pushes: list[tuple[object, dict[str, object]]] = []

    async def fake_push(_db: AsyncSession, user_id: object, payload: dict[str, object]) -> int:
        pushes.append((user_id, payload))
        return 1

    monkeypatch.setattr(break_glass_service, "send_to_user", fake_push)
    code = pyotp.TOTP(secret).at(datetime.now(UTC) + timedelta(seconds=30))
    await break_glass_service.approve(db, req, security_admin_user, code)
    await break_glass_service.commit_and_notify(db, req)
    assert req.status is BreakGlassStatus.approved
    assert req.approved_by == security_admin_user.id
    assert req.decided_at is not None
    assert req.expires_at is not None
    assert req.mfa_verified is True
    assert req.expires_at - req.decided_at == timedelta(minutes=req.duration_minutes)
    window = await break_glass_service.active_window(db, test_user.id)
    assert window is not None and window.id == req.id
    approve_event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "break_glass.approve",
            AuditEvent.resource_id == str(req.id),
        )
    )
    assert approve_event is not None
    safety = await db.scalar(select(SafetyEvent).where(SafetyEvent.kind == "break_glass.approve"))
    assert safety is not None
    assert pushes and pushes[0][0] == test_user.id


async def test_revoke_closes_window(
    db: AsyncSession, test_user: User, operator_user: User, security_admin_user: User
) -> None:
    """撤销后窗口立即失效并写审计。"""

    req = await _request(db, test_user, operator_user)
    req.status = BreakGlassStatus.approved
    req.decided_at = datetime.now(UTC)
    req.expires_at = req.decided_at + timedelta(minutes=req.duration_minutes)
    await db.commit()
    await break_glass_service.revoke(db, req, security_admin_user)
    await db.commit()
    assert req.status is BreakGlassStatus.revoked
    assert await break_glass_service.active_window(db, test_user.id) is None
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "break_glass.revoke",
            AuditEvent.resource_id == str(req.id),
        )
    )
    assert event is not None


async def test_active_window_marks_expired(
    db: AsyncSession, test_user: User, operator_user: User
) -> None:
    """过期的 approved 窗口被顺手置为 expired 并写审计。"""

    req = await _request(db, test_user, operator_user)
    now = datetime.now(UTC)
    req.status = BreakGlassStatus.approved
    req.decided_at = now - timedelta(hours=2)
    req.expires_at = now - timedelta(hours=1)
    await db.commit()
    assert await break_glass_service.active_window(db, test_user.id) is None
    await db.refresh(req)
    # status 列为 String(16)，回读是原始字符串，按值断言
    assert req.status == BreakGlassStatus.expired.value
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "break_glass.expire",
            AuditEvent.resource_id == str(req.id),
        )
    )
    assert event is not None


async def test_user_grant_scoped_to_single_run(db: AsyncSession, test_user: User) -> None:
    """用户主动授权直接生效、绑定单一 Run，且不等价于 break-glass 窗口。"""

    run_id = await _owned_run(db, test_user)
    grant = await break_glass_service.user_grant(
        db, test_user, run_id=run_id, fields=["arguments"], duration_minutes=15
    )
    await db.commit()
    assert grant.status is BreakGlassStatus.approved
    assert grant.ticket == "user-grant"
    assert grant.requested_by == test_user.id
    assert grant.target_user_id == test_user.id
    assert grant.run_id == run_id
    assert grant.mfa_verified is False
    active = await break_glass_service.active_user_grant(db, test_user.id, run_id)
    assert active is not None and active.id == grant.id
    # 用户授权只对声明的那一个 Run 生效，也不构成全局 break-glass 窗口
    assert await break_glass_service.active_user_grant(db, test_user.id, uuid.uuid4()) is None
    assert await break_glass_service.active_window(db, test_user.id) is None
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "diagnostics.grant",
            AuditEvent.resource_id == str(grant.id),
        )
    )
    assert event is not None


async def test_user_grant_expires(db: AsyncSession, test_user: User) -> None:
    """过期的用户授权被顺手置为 expired，对诊断端点立即收回。"""

    run_id = await _owned_run(db, test_user)
    grant = await break_glass_service.user_grant(
        db, test_user, run_id=run_id, fields=["arguments"], duration_minutes=15
    )
    now = datetime.now(UTC)
    grant.decided_at = now - timedelta(hours=1)
    grant.expires_at = now - timedelta(minutes=45)
    await db.commit()
    assert await break_glass_service.active_user_grant(db, test_user.id, run_id) is None
    await db.refresh(grant)
    assert grant.status == BreakGlassStatus.expired.value
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "break_glass.expire",
            AuditEvent.resource_id == str(grant.id),
        )
    )
    assert event is not None


async def test_approve_rejects_recovery_code_without_consuming_it(
    db: AsyncSession, test_user: User, operator_user: User, security_admin_user: User
) -> None:
    """恢复码只能用于登录，不能批准紧急诊断窗口。"""
    security_admin_user.mfa_enabled = False
    security_admin_user.mfa_secret_ref = None
    await db.commit()
    secret, _ = await mfa_service.begin_enrollment(db, security_admin_user)
    recovery = await mfa_service.verify_and_enable(
        db, security_admin_user, pyotp.TOTP(secret).now()
    )
    req = await _request(db, test_user, operator_user)
    await db.commit()
    with pytest.raises(MfaError) as rejected:
        await break_glass_service.approve(db, req, security_admin_user, recovery[0])
    assert rejected.value.code == "MFA_CODE_INVALID"
    assert req.status is BreakGlassStatus.pending
    assert req.approved_by is None
    await mfa_service.challenge(db, security_admin_user, recovery[0])
