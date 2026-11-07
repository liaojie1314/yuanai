"""审计查询入口。"""

import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime

from app.api.deps import DB, require_permission
from app.schemas.admin_read import AuditListResponse
from app.services.governance import admin_read

router = APIRouter(
    prefix="/admin/audit-log",
    tags=["admin"],
    dependencies=[Depends(require_permission("admin.audit:read"))],
)


@router.get("", response_model=AuditListResponse)
async def list_audit(
    db: DB,
    action: str = "",
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    actor_user_id: uuid.UUID | None = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
) -> AuditListResponse:
    """过滤审计事件并校验哈希链。"""
    return await admin_read.list_audit(db, action, limit, offset, actor_user_id, since, until)
