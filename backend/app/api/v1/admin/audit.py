"""运营后台审计链查询（phase-8 §4）。"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy import func, select

from app.api.deps import DB, require_permission
from app.models.audit import AuditEvent
from app.services.governance import audit_service

router = APIRouter(
    prefix="/admin/audit-log",
    tags=["admin"],
    dependencies=[Depends(require_permission("admin.audit:read"))],
)


class AuditItem(BaseModel):
    """审计事件行。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: int
    occurred_at: str
    actor_user_id: uuid.UUID | None
    actor_role: str | None
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    detail: dict[str, Any] | None


class AuditListResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    events: list[AuditItem]
    total: int
    chain_valid: bool


@router.get("", response_model=AuditListResponse)
async def list_audit(
    db: DB, action: str = "", limit: int = 100, offset: int = 0
) -> AuditListResponse:
    """审计链查询；顺带返回全链校验结果（防篡改巡检）。"""

    stmt = select(AuditEvent)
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
                detail=e.detail,
            )
            for e in rows
        ],
        total=int(total),
        chain_valid=await audit_service.verify_chain(db),
    )
