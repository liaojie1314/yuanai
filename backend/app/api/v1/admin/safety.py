"""安全事件查询入口。"""

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, require_permission
from app.schemas.admin_read import SafetyListResponse
from app.services.governance import admin_read

router = APIRouter(
    prefix="/admin/safety-events",
    tags=["admin"],
    dependencies=[Depends(require_permission("admin.safety:read"))],
)


@router.get("", response_model=SafetyListResponse)
async def list_safety(
    db: DB,
    kind: str = "",
    severity: str = "",
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> SafetyListResponse:
    """返回脱敏安全事件。"""
    return await admin_read.list_safety(db, kind, severity, limit, offset)
