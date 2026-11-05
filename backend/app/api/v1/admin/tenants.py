"""运营后台租户列表（phase-8 §4）。"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy import func, select

from app.api.deps import DB, require_permission
from app.models.tenant import Tenant
from app.models.user import User

router = APIRouter(
    prefix="/admin/tenants",
    tags=["admin"],
    dependencies=[Depends(require_permission("admin.tenants:read"))],
)


class TenantItem(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: uuid.UUID
    name: str
    namespace: str
    kind: str
    members: int


class TenantListResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    tenants: list[TenantItem]


@router.get("", response_model=TenantListResponse)
async def list_tenants(db: DB) -> TenantListResponse:
    """租户列表与成员数（最新 200 条）。"""

    rows = (
        await db.execute(
            select(Tenant, func.count(User.id))
            .outerjoin(User, User.tenant_id == Tenant.id)
            .group_by(Tenant.id)
            .order_by(Tenant.created_at.desc())
            .limit(200)
        )
    ).all()
    return TenantListResponse(
        tenants=[
            TenantItem(
                id=t.id, name=t.name, namespace=t.namespace, kind=t.kind.value, members=int(n or 0)
            )
            for t, n in rows
        ]
    )
