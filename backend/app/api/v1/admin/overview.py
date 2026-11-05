"""运营后台 overview：一屏聚合（phase-8 §4.2）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from app.api.deps import DB, require_permission
from app.services.governance.usage_queries import overview as overview_query

router = APIRouter(
    prefix="/admin/overview",
    tags=["admin"],
    dependencies=[Depends(require_permission("admin.runs:read"))],
)


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class OverviewResponse(_CamelModel):
    """一屏聚合响应。"""

    data: dict[str, Any]


@router.get("", response_model=OverviewResponse)
async def get_overview(db: DB, hours: int = 24) -> OverviewResponse:
    """最近 N 小时（默认 24，上限 720）的运行/成本/审批/节点聚合。"""

    since = datetime.now(UTC) - timedelta(hours=max(1, min(hours, 720)))
    return OverviewResponse(data=await overview_query(db, since))
