"""运营列表和用户管理；响应对象在服务层去除敏感字段。"""

import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditEvent
from app.models.safety_event import SafetyEvent
from app.models.tenant import Tenant
from app.models.user import User
from app.schemas.admin_read import (
    AdminUserItem,
    AdminUserListResponse,
    AdminUserPatchRequest,
    AuditItem,
    AuditListResponse,
    SafetyItem,
    SafetyListResponse,
    TenantItem,
    TenantListResponse,
)
from app.services.governance import audit_service
from app.services.governance.tenant_service import validate_role


def _public_detail(detail: dict[str, object] | None) -> dict[str, object]:
    """事件生产者的任意正文不自动成为运营可读内容，只公开治理元数据。"""
    allowed = {
        "code",
        "error_code",
        "enabled",
        "created",
        "state",
        "limit",
        "role",
        "isActive",
        "model",
        "tool",
        "source_run_id",
        "source_step",
        "arguments_hash",
        "note_hash",
        "reenqueue",
        "scope",
        "version",
        "requested_model",
        "actual_model",
    }
    return {
        key: value
        for key, value in (detail or {}).items()
        if key in allowed and isinstance(value, (str, int, float, bool))
    }


async def list_users(
    db: AsyncSession,
    q: str = "",
    limit: int = 50,
    offset: int = 0,
) -> AdminUserListResponse:
    """按邮箱/用户名前缀检索用户。"""

    stmt = select(User)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(User.email.ilike(like), User.username.ilike(like)))
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (
            await db.execute(
                stmt.order_by(User.created_at.desc()).limit(min(limit, 200)).offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return AdminUserListResponse(
        users=[
            AdminUserItem(
                id=u.id,
                email=u.email,
                username=u.username,
                role=u.role,
                is_active=u.is_active,
                mfa_enabled=u.mfa_enabled,
                created_at=u.created_at.isoformat(),
            )
            for u in rows
        ],
        total=int(total),
    )


async def patch_user(
    user_id: uuid.UUID,
    req: AdminUserPatchRequest,
    db: AsyncSession,
    actor: User,
) -> None:
    """变更角色或停用；全部动作进审计。"""

    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(404, {"code": "USER_NOT_FOUND", "message": "用户不存在"})
    if req.role is not None:
        if not validate_role(req.role):
            raise HTTPException(422, {"code": "ROLE_INVALID", "message": "非法角色"})
        target.role = req.role
    if req.is_active is not None:
        target.is_active = req.is_active
    await audit_service.record(
        db,
        action="admin.user.update",
        actor=actor,
        tenant_id=target.tenant_id,
        resource_type="user",
        resource_id=str(target.id),
        outcome="success",
        detail={"role": req.role, "isActive": req.is_active},
    )
    await db.commit()


async def list_tenants(db: AsyncSession, limit: int = 100, offset: int = 0) -> TenantListResponse:
    """租户列表与成员数（最新 200 条）。"""

    rows = (
        await db.execute(
            select(Tenant, func.count(User.id))
            .outerjoin(User, User.tenant_id == Tenant.id)
            .group_by(Tenant.id)
            .order_by(Tenant.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return TenantListResponse(
        tenants=[
            TenantItem(
                id=t.id, name=t.name, namespace=t.namespace, kind=t.kind.value, members=int(n or 0)
            )
            for t, n in rows
        ]
    )


async def list_audit(
    db: AsyncSession,
    action: str = "",
    limit: int = 100,
    offset: int = 0,
    actor_user_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> AuditListResponse:
    """审计链查询；顺带返回全链校验结果（防篡改巡检）。"""

    stmt = select(AuditEvent)
    if since and until and since > until:
        raise HTTPException(
            422, {"code": "TIME_RANGE_INVALID", "message": "开始时间不能晚于结束时间"}
        )
    if actor_user_id is not None:
        stmt = stmt.where(AuditEvent.actor_user_id == actor_user_id)
    if since is not None:
        stmt = stmt.where(AuditEvent.occurred_at >= since)
    if until is not None:
        stmt = stmt.where(AuditEvent.occurred_at <= until)
    if action:
        stmt = stmt.where(AuditEvent.action.ilike(f"{action}%"))
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (
            await db.execute(
                stmt.order_by(AuditEvent.id.desc()).limit(min(limit, 500)).offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return AuditListResponse(
        events=[
            AuditItem(
                id=e.id,
                occurred_at=e.occurred_at.isoformat(),
                actor_user_id=e.actor_user_id,
                actor_role=e.actor_role,
                action=e.action,
                resource_type=e.resource_type,
                resource_id=e.resource_id,
                outcome=e.outcome,
                detail=_public_detail(e.detail),
            )
            for e in rows
        ],
        total=int(total),
        chain_valid=await audit_service.verify_chain(db),
    )


async def list_safety(
    db: AsyncSession, kind: str = "", severity: str = "", limit: int = 100, offset: int = 0
) -> SafetyListResponse:
    """分页读取脱敏安全事件。"""
    stmt = select(SafetyEvent)
    if kind:
        stmt = stmt.where(SafetyEvent.kind == kind)
    if severity:
        stmt = stmt.where(SafetyEvent.severity == severity)
    rows = (
        (
            await db.execute(
                stmt.order_by(SafetyEvent.id.desc()).limit(min(limit, 500)).offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return SafetyListResponse(
        events=[
            SafetyItem(
                id=e.id,
                kind=e.kind,
                severity=e.severity.value,
                user_id=e.user_id,
                tenant_id=e.tenant_id,
                subject_type=e.subject_type,
                subject_id=e.subject_id,
                detail=_public_detail(e.detail),
                created_at=e.created_at.isoformat(),
            )
            for e in rows
        ]
    )
