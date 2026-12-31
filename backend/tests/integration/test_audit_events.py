"""审计哈希链的落库、不可变性与埋点行为。"""

import asyncio
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.assistant import Assistant
from app.models.audit import AuditEvent
from app.models.user import User
from app.services.governance.audit_service import GENESIS_HASH, record, verify_chain
from tests.conftest import TestSessionLocal
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401


async def _last_events(db: AsyncSession, action: str) -> list[AuditEvent]:
    result = await db.execute(
        select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id.desc())
    )
    return list(result.scalars())


async def test_chain_appends_and_verifies(db: AsyncSession, test_user: User) -> None:
    await record(
        db,
        action="auth.login",
        actor=test_user,
        tenant_id=test_user.tenant_id,
        resource_type="user",
        resource_id=str(test_user.id),
        outcome="success",
        detail={"method": "password"},
    )
    await record(
        db,
        action="admin.user.update",
        actor=test_user,
        tenant_id=test_user.tenant_id,
        resource_type="user",
        resource_id=str(uuid.uuid4()),
        outcome="success",
    )
    await db.commit()

    events = (await db.execute(select(AuditEvent).order_by(AuditEvent.id))).scalars().all()
    assert len(events) >= 2
    assert events[0].prev_hash == GENESIS_HASH  # type: ignore[index]
    assert await verify_chain(db) is True


async def test_trigger_blocks_update_and_delete(db: AsyncSession, test_user: User) -> None:
    await record(
        db, action="x.y", actor=test_user, resource_type="t", resource_id="1", outcome="success"
    )
    await db.commit()
    # 先取标量再操作：rollback 会过期 ORM 实例，事后访问属性触发同步懒加载
    evt_id = (
        await db.execute(select(AuditEvent.id).order_by(AuditEvent.id.desc()).limit(1))
    ).scalar_one()

    def _message(error: Exception) -> str:
        orig = getattr(error, "orig", None)
        return f"{error} {orig or ''}"

    with pytest.raises(DBAPIError) as info:
        await db.execute(
            update(AuditEvent).where(AuditEvent.id == evt_id).values(detail={"forged": True})
        )
    assert "append-only" in _message(info.value)
    await db.rollback()

    with pytest.raises(DBAPIError) as info:
        await db.execute(delete(AuditEvent).where(AuditEvent.id == evt_id))
    assert "append-only" in _message(info.value)
    await db.rollback()


async def test_forged_insert_breaks_chain(db: AsyncSession, test_user: User) -> None:
    """触发器只挡 UPDATE/DELETE；伪造 INSERT 须被 verify_chain 识破。"""

    await record(
        db, action="a.b", actor=test_user, resource_type="t", resource_id="1", outcome="success"
    )
    await db.commit()
    db.add(
        AuditEvent(
            action="forged.action",
            actor_user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            resource_type="t",
            resource_id="2",
            outcome="success",
            detail={},
            prev_hash=GENESIS_HASH,
            hash="0" * 64,
        )
    )
    await db.commit()
    assert await verify_chain(db) is False


async def test_concurrent_append_keeps_chain(test_user: User) -> None:
    """并发 append 依赖事务级咨询锁串行化，链不得断裂。"""

    async def one(i: int) -> None:
        async with TestSessionLocal() as session:
            await record(
                session,
                action="concurrent.test",
                actor=test_user,
                tenant_id=test_user.tenant_id,
                resource_type="t",
                resource_id=str(i),
                outcome="success",
            )
            await session.commit()

    await asyncio.gather(*(one(i) for i in range(5)))
    async with TestSessionLocal() as db:
        assert await verify_chain(db) is True


async def test_login_success_and_failure_audited(
    client: AsyncClient, db: AsyncSession, test_user: User
) -> None:
    ok = await client.post(
        "/api/v1/auth/login",
        json={"email": test_user.email, "password": "Test1234!"},
    )
    assert ok.status_code == 200
    bad = await client.post(
        "/api/v1/auth/login",
        json={"email": test_user.email, "password": "WrongPass1!"},
    )
    assert bad.status_code == 401

    events = await _last_events(db, "auth.login")
    outcomes = [e.outcome for e in events[:2]]
    assert "success" in outcomes
    assert "failure" in outcomes
    # detail 最小化：不含正文类字段
    for e in events:
        assert set((e.detail or {}).keys()) <= {"reason", "method"}


async def test_register_audited(client: AsyncClient, db: AsyncSession) -> None:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "audit-register@example.com",
            "username": "auditregister",
            "password": "Test1234!",
            "verifyCode": "888888",
        },
    )
    assert resp.status_code in (200, 201), resp.text
    events = await _last_events(db, "auth.register")
    assert events and events[0].outcome == "success"


async def test_agent_run_create_audited(
    client: AsyncClient, db: AsyncSession, test_user: User, auth_headers: dict[str, str]
) -> None:
    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="审计测试助理",
        default_model="runtime-test-model",
    )
    db.add(assistant)
    await db.commit()
    await db.refresh(assistant)

    resp = await client.post(
        "/api/v1/agent/runs",
        headers=auth_headers,
        json={
            "assistantId": str(assistant.id),
            "goal": "审计链路测试",
            "idempotencyKey": "audit-1",
        },
    )
    assert resp.status_code == 202, resp.text
    events = await _last_events(db, "agent.run.create")
    assert events and events[0].resource_id == resp.json()["id"]
    assert events[0].tenant_id == test_user.tenant_id


async def test_high_risk_tool_call_audited(db: AsyncSession, test_user: User) -> None:
    """external_side_effect 级工具落审计，detail 只带参数摘要哈希。"""

    from app.services.tool_runtime_service import ToolRuntimeService
    from app.tools.contracts import ToolRisk

    service = ToolRuntimeService.__new__(ToolRuntimeService)  # 绕过默认注册表
    service.registry = _StubRegistry(ToolRisk.external_side_effect)
    execution = await service.create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="send_message",
        arguments={"to": "someone@example.com", "body": "hi"},
        execution_location="cloud",
        db=db,
    )
    await db.commit()

    events = await _last_events(db, "tool.high_risk_call")
    assert events
    evt = events[0]
    assert evt.resource_id == str(execution.id)
    assert set((evt.detail or {}).keys()) == {"tool", "arguments_hash"}
    assert "someone@example.com" not in str(evt.detail)


async def test_low_risk_tool_not_audited_as_high_risk(db: AsyncSession, test_user: User) -> None:
    from app.services.tool_runtime_service import ToolRuntimeService
    from app.tools.contracts import ToolRisk

    service = ToolRuntimeService.__new__(ToolRuntimeService)
    service.registry = _StubRegistry(ToolRisk.read)
    await service.create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="read_value",
        arguments={"key": "k"},
        execution_location="cloud",
        db=db,
    )
    await db.commit()
    assert not await _last_events(db, "tool.high_risk_call")


class _StubRegistry:
    """只实现 create_execution 用到的两个方法；风险等级可注入。"""

    def __init__(self, risk: "ToolRisk") -> None:  # noqa: F821
        from app.tools.contracts import SideEffect, ToolSpec
        from app.tools.contracts import ToolRisk as _ToolRisk

        self.spec = ToolSpec(
            name="stub",
            version="1.0.0",
            description="审计测试桩",
            input_schema={"type": "object"},
            risk_level=risk,
            data_region="local",
            execution_location="either",
            side_effect=SideEffect.external if risk != _ToolRisk.read else SideEffect.none,
        )

    def get_spec(self, name: str) -> "ToolSpec":  # noqa: F821
        # 治理边界要求 registry 返回的描述与请求工具同名；桩只替换风险等级。
        return self.spec.model_copy(update={"name": name})

    def validate_arguments(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
        return arguments
