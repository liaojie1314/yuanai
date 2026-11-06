"""运营后台审批与自动化脱敏视图。"""

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, require_permission
from app.schemas.admin_operations import ApprovalListResponse, AutomationListResponse
from app.services.governance import admin_operations

approvals = APIRouter(
    prefix="/admin/approvals",
    tags=["admin"],
    dependencies=[Depends(require_permission("admin.approvals:read"))],
)
automations = APIRouter(
    prefix="/admin/automations",
    tags=["admin"],
    dependencies=[Depends(require_permission("admin.automations:read"))],
)


@approvals.get("", response_model=ApprovalListResponse)
async def list_approvals(
    db: DB, status: str = "", limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)
) -> ApprovalListResponse:
    """返回分页的审批状态。"""
    return await admin_operations.list_approvals(db, status, limit, offset)


@automations.get("", response_model=AutomationListResponse)
async def list_automations(
    db: DB, limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)
) -> AutomationListResponse:
    """返回自动化运行聚合。"""
    return await admin_operations.list_automations(db, limit, offset)
