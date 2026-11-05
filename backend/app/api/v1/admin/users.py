"""运营后台 users：检索与角色/停用管理（phase-8 §4）。"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy import func, or_, select

from app.api.deps import DB, require_permission
from app.models.user import User
from app.services.governance import audit_service
from app.services.governance.tenant_service import validate_role

router = APIRouter(prefix="/admin/users", tags=["admin"])


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class AdminUserItem(_CamelModel):
    """用户行（不含邮箱验证等敏感细节）。"""

    id: uuid.UUID
    email: str
    username: str
    role: str
    is_active: bool
    mfa_enabled: bool
    created_at: str


class AdminUserListResponse(_CamelModel):
    users: list[AdminUserItem]
    total: int


class AdminUserPatchRequest(_CamelModel):
    """角色变更或停用；role 必须在 7 值白名单内。"""

    role: str | None = None
    is_active: bool | None = None


@router.get("", response_model=AdminUserListResponse)
async def list_users(
    db: DB,
    _: User = Depends(require_permission("admin.users:read")),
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


@router.patch("/{user_id}", status_code=204)
async def patch_user(
    user_id: uuid.UUID,
    req: AdminUserPatchRequest,
    db: DB,
    actor: User = Depends(require_permission("admin.users:write")),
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
