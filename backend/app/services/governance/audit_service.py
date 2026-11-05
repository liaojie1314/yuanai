"""审计服务：哈希链唯一写入口。

并发写依赖事务级咨询锁（pg_advisory_xact_lock）串行化 append，
验证用 verify_chain 全量重算；任何伪造或篡改都会破坏链。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, SessionTransaction
from sqlalchemy.util.concurrency import await_only

from app.models.audit import AuditEvent, AuditOutcome
from app.models.user import User

GENESIS_HASH = "0" * 64
# 审计链串行化用的事务级咨询锁键（任意固定 bigint，避免与他人撞库）
_CHAIN_LOCK_KEY = 730817


def canonical_fields(
    *,
    prev_hash: str,
    action: str,
    actor_user_id: str | None,
    actor_role: str | None = None,
    hash_version: int = 2,
    tenant_id: str | None,
    resource_type: str = "",
    resource_id: str | None = None,
    outcome: str = "success",
    detail: dict[str, object] | None = None,
    occurred_at: str,
) -> dict[str, Any]:
    """返回参与哈希计算的字段（键序无关，verify_chain 重算不漂移）。"""

    fields: dict[str, Any] = {
        "action": action,
        "actor_user_id": actor_user_id,
        "tenant_id": tenant_id,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "outcome": outcome,
        "detail": detail or {},
        "occurred_at": occurred_at,
        "prev_hash": prev_hash,
    }
    if hash_version >= 2:
        fields["actor_role"] = actor_role
        fields["hash_version"] = hash_version
    return fields


def hash_event(fields: dict[str, Any]) -> str:
    """对规范化字段计算 sha256 哈希。"""

    payload = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256((fields["prev_hash"] + payload).encode()).hexdigest()


async def record(
    db: AsyncSession,
    *,
    action: str,
    actor: User | None = None,
    actor_user_id: uuid.UUID | None = None,
    actor_role: str | None = None,
    tenant_id: uuid.UUID | None = None,
    resource_type: str = "",
    resource_id: str | None = None,
    outcome: AuditOutcome | str = AuditOutcome.success,
    detail: dict[str, object] | None = None,
) -> None:
    """在当前事务内追加一条审计事件（不 commit，由调用方事务边界收口）。

    actor 优先取 User 对象（带出 role/tenant）；service 层只有 id 时传
    actor_user_id。事务级咨询锁保证并发 append 串行化：同一时刻只有一个
    事务能读到「真链尾」并写入下一条。
    """

    outcome_value = outcome.value if isinstance(outcome, AuditOutcome) else str(outcome)
    occurred_at = datetime.now(UTC)
    effective_actor_id = actor.id if actor is not None else actor_user_id
    effective_tenant_id = (
        tenant_id if tenant_id is not None else (actor.tenant_id if actor else None)
    )
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _CHAIN_LOCK_KEY})
    db.info["audit_chain_held"] = True
    # 走 execute 而非 scalar：不给其他服务的 scalar 断言（如审批行锁测试）添噪音
    last_result = await db.execute(text("SELECT hash FROM audit_events ORDER BY id DESC LIMIT 1"))
    last = last_result.scalar()
    prev_hash = last if isinstance(last, str) else GENESIS_HASH
    fields = canonical_fields(
        prev_hash=prev_hash,
        action=action,
        actor_user_id=str(effective_actor_id) if effective_actor_id is not None else None,
        actor_role=actor.role if actor is not None else actor_role,
        tenant_id=str(effective_tenant_id) if effective_tenant_id is not None else None,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome_value,
        detail=detail,
        occurred_at=occurred_at.isoformat(),
    )
    db.add(
        AuditEvent(
            occurred_at=occurred_at,
            actor_user_id=effective_actor_id,
            actor_role=actor.role if actor is not None else actor_role,
            tenant_id=effective_tenant_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome_value,
            detail=detail,
            prev_hash=prev_hash,
            hash_version=2,
            hash=hash_event(fields),
        )
    )
    await db.flush()
    from app.core.metrics import GOV_AUDIT_EVENTS_TOTAL

    GOV_AUDIT_EVENTS_TOTAL.inc(action=action, outcome=outcome_value)


async def verify_chain(db: AsyncSession, limit: int | None = None) -> bool:
    """按 id 序重算整条哈希链；任何一环对不上即返回 False。"""

    stmt = select(AuditEvent).order_by(AuditEvent.id.asc())
    if limit is not None:
        stmt = stmt.limit(limit)
    result = await db.execute(stmt)
    prev_hash = GENESIS_HASH
    for row in result.scalars():
        fields = canonical_fields(
            prev_hash=row.prev_hash,
            action=row.action,
            actor_user_id=str(row.actor_user_id) if row.actor_user_id is not None else None,
            actor_role=row.actor_role,
            hash_version=row.hash_version,
            tenant_id=str(row.tenant_id) if row.tenant_id is not None else None,
            resource_type=row.resource_type,
            resource_id=row.resource_id,
            outcome=row.outcome,
            detail=row.detail,
            occurred_at=row.occurred_at.isoformat(),
        )
        if row.prev_hash != prev_hash or hash_event(fields) != row.hash:
            return False
        prev_hash = row.hash
    return True


async def record_outside_transaction(
    db: AsyncSession,
    *,
    action: str,
    actor: User | None,
    resource_type: str,
    resource_id: str,
    outcome: str,
    detail: dict[str, object],
) -> None:
    """独立写拒绝审计；外层持链锁时在其提交/回滚释放锁后追加。"""
    actor_id = actor.id if actor else None
    actor_role = actor.role if actor else None
    tenant_id = actor.tenant_id if actor else None
    bind = db.bind

    async def write() -> None:
        async with async_sessionmaker(bind, expire_on_commit=False)() as evidence:
            await record(
                evidence,
                action=action,
                actor_user_id=actor_id,
                actor_role=actor_role,
                tenant_id=tenant_id,
                resource_type=resource_type,
                resource_id=resource_id,
                outcome=outcome,
                detail=detail,
            )
            await evidence.commit()

    if db.info.get("audit_chain_held"):
        db.info.setdefault("deferred_audits", []).append(write)
    else:
        await write()


@event.listens_for(Session, "after_transaction_end")
def _flush_deferred_audits(session: Session, transaction: SessionTransaction) -> None:
    """根事务结束释放咨询锁后，将延后的拒绝审计写入独立事务。"""
    if transaction.parent is not None:
        return
    session.info.pop("audit_chain_held", None)
    pending: list[Callable[[], Awaitable[None]]] = session.info.pop("deferred_audits", [])
    for write in pending:
        await_only(write())
