"""运营用户检索与角色管理入口。"""

import uuid

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, require_permission
from app.models.user import User
from app.schemas.admin_read import AdminUserListResponse, AdminUserPatchRequest
from app.services.governance import admin_read

router = APIRouter(prefix="/admin/users", tags=["admin"])


@router.get("", response_model=AdminUserListResponse)
async def list_users(
    db: DB,
    _: User = Depends(require_permission("admin.users:read")),
    q: str = "",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> AdminUserListResponse:
    """检索用户并返回分页总数。"""
    return await admin_read.list_users(db, q, limit, offset)


@router.patch("/{user_id}", status_code=204)
async def patch_user(
    user_id: uuid.UUID,
    req: AdminUserPatchRequest,
    db: DB,
    actor: User = Depends(require_permission("admin.users:write")),
) -> None:
    """管理用户角色或停用状态并记录审计。"""
    await admin_read.patch_user(user_id, req, db, actor)
