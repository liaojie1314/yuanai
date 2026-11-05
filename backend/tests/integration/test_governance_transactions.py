"""治理事件的事务与嵌套保存点边界。"""

import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditEvent
from app.models.user import User
from app.services.governance import audit_service, flag_service
from tests.unit.test_flag_service import _FakeRedis


async def test_flag_savepoint_commit_waits_for_outer_commit(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """保存点提交尚未让其他会话看见新值，不能提前广播。"""
    fake = _FakeRedis()
    monkeypatch.setattr(flag_service, "redis_client", fake)
    async with db.begin_nested():
        await flag_service.upsert_flag(db, "tool.demo.disabled", enabled=True)
    assert await fake.get(flag_service.VERSION_KEY) is None
    await db.commit()
    assert await fake.get(flag_service.VERSION_KEY) == "1"


async def test_savepoint_rollback_preserves_outer_flag_invalidation(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """内部回滚只取消内部写入，外层开关提交仍广播版本。"""
    fake = _FakeRedis()
    monkeypatch.setattr(flag_service, "redis_client", fake)
    await flag_service.upsert_flag(db, "tool.outer.disabled", enabled=True)
    nested = await db.begin_nested()
    await flag_service.upsert_flag(db, "tool.inner.disabled", enabled=True)
    await nested.rollback()
    await db.commit()
    assert await fake.get(flag_service.VERSION_KEY) == "1"


@pytest.mark.parametrize("commit_outer", [False, True])
async def test_denial_does_not_deadlock_on_outer_audit_lock(
    db: AsyncSession, test_user: User, commit_outer: bool
) -> None:
    """外层已写审计时拒绝不能自锁，结束事务后链中仍有拒绝记录。"""
    await audit_service.record(db, action="outer.change", actor=test_user)
    await asyncio.wait_for(
        flag_service.record_denial(
            db,
            kind="policy_denied",
            user=test_user,
            subject_type="tool",
            subject_id="deny-after-audit",
            code="TOOL_DENIED",
        ),
        timeout=1.5,
    )
    if commit_outer:
        await db.commit()
    else:
        await db.rollback()
    assert await db.scalar(
        select(AuditEvent.id).where(AuditEvent.resource_id == "deny-after-audit")
    )
    assert await audit_service.verify_chain(db)
