"""运营后台系统健康（phase-8 §4）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from app.api.deps import DB, require_permission
from app.services.governance.usage_queries import system_health

router = APIRouter(
    prefix="/admin/system-health",
    tags=["admin"],
    dependencies=[Depends(require_permission("admin.system:read"))],
)


class SystemHealthResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    data: dict[str, Any]


@router.get("", response_model=SystemHealthResponse)
async def get_system_health(db: DB) -> SystemHealthResponse:
    """DB/Redis/队列一体化健康快照。"""

    return SystemHealthResponse(data=await system_health(db))
