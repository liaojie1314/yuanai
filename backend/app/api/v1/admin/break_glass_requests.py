"""紧急诊断工单的可审阅列表入口。"""

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, require_permission
from app.models.break_glass import BreakGlassStatus
from app.models.user import User
from app.schemas.admin_break_glass import AdminBreakGlassPage
from app.services.governance.admin_break_glass import list_requests

router = APIRouter(prefix="/admin/break-glass", tags=["admin"])


@router.get("", response_model=AdminBreakGlassPage)
async def get_requests(
    db: DB,
    actor: User = Depends(require_permission("admin.break_glass:request")),
    status: BreakGlassStatus | None = None,
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> AdminBreakGlassPage:
    """按真实权限范围与状态分页读取工单。"""
    return await list_requests(db, actor, status, limit, offset)
