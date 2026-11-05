"""运营后台安全事件（phase-8 §4）。"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy import select

from app.api.deps import DB, require_permission
from app.models.safety_event import SafetyEvent

router = APIRouter(
    prefix="/admin/safety-events",
    tags=["admin"],
    dependencies=[Depends(require_permission("admin.safety:read"))],
)


class SafetyItem(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: int
    kind: str
    severity: str
    user_id: uuid.UUID | None
    tenant_id: uuid.UUID | None
    subject_type: str | None
    subject_id: str | None
    detail: dict[str, Any] | None
    created_at: str


class SafetyListResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    events: list[SafetyItem]


@router.get("", response_model=SafetyListResponse)
async def list_safety(
    db: DB, kind: str = "", severity: str = "", limit: int = 100
) -> SafetyListResponse:
    stmt = select(SafetyEvent)
    if kind:
        stmt = stmt.where(SafetyEvent.kind == kind)
    if severity:
        stmt = stmt.where(SafetyEvent.severity == severity)
    rows = (
        (await db.execute(stmt.order_by(SafetyEvent.id.desc()).limit(min(limit, 500))))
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
                detail=e.detail,
                created_at=e.created_at.isoformat(),
            )
            for e in rows
        ]
    )
