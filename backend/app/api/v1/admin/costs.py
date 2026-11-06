"""运营后台成本拆分（phase-8 §4.2）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from app.api.deps import DB, require_permission
from app.services.governance.usage_queries import cost_breakdown

router = APIRouter(
    prefix="/admin/usage/cost",
    tags=["admin"],
    dependencies=[Depends(require_permission("admin.costs:read"))],
)


class CostRow(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    key: str
    label: str | None = None
    tokens: int
    cost_cny: float


class CostResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    group_by: str
    since: str
    rows: list[CostRow]


@router.get("", response_model=CostResponse)
async def get_costs(db: DB, group_by: str = "model", days: int = 30) -> CostResponse:
    if group_by not in {"model", "user", "assistant", "automation"}:
        raise HTTPException(422, {"code": "GROUP_BY_INVALID", "message": "分组维度非法"})
    since = datetime.now(UTC) - timedelta(days=max(1, min(days, 365)))
    rows = await cost_breakdown(db, since, group_by)
    return CostResponse(
        group_by=group_by, since=since.isoformat(), rows=[CostRow(**r) for r in rows]
    )
