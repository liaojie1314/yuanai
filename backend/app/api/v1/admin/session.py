"""管理应用导航与深链守卫所需的会话能力。"""

from fastapi import APIRouter, Depends

from app.api.deps import require_permission
from app.models.user import User
from app.schemas.admin_session import AdminSession
from app.services.governance.rbac_service import ROLE_PERMISSIONS

router = APIRouter(prefix="/admin/session", tags=["admin"])


@router.get("", response_model=AdminSession)
async def get_session(actor: User = Depends(require_permission("admin.runs:read"))) -> AdminSession:
    """四类后台角色均有运行只读权限，其余角色无法获取后台入口。"""
    return AdminSession(
        user_id=actor.id, role=actor.role, permissions=sorted(ROLE_PERMISSIONS[actor.role])
    )
