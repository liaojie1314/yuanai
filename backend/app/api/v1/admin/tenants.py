"""运营租户聚合入口。"""

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, require_permission
from app.schemas.admin_read import TenantListResponse
from app.services.governance import admin_read

router = APIRouter(
    prefix="/admin/tenants",
    tags=["admin"],
    dependencies=[Depends(require_permission("admin.tenants:read"))],
)


@router.get("", response_model=TenantListResponse)
async def list_tenants(
    db: DB, limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)
) -> TenantListResponse:
    """返回租户及成员计数。"""
    return await admin_read.list_tenants(db, limit, offset)
