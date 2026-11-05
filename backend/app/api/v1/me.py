"""用户控制中心的诊断授权 API。

默认路径是用户主动授权：本人为自己的单个 Run 限时放开诊断字段，
诊断端点与 break-glass 窗口走同一消费出口，动作全部进审计。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy import select

from app.api.deps import DB, CurrentUser
from app.models.agent_run import AgentRun
from app.services.governance import break_glass_service
from app.services.governance.break_glass_service import BreakGlassError

router = APIRouter(prefix="/me", tags=["me"])


class DiagnosticsGrantRequest(BaseModel):
    """用户主动授权诊断的请求体：限定字段与时限，一次只授权一个 Run。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    run_id: uuid.UUID
    fields: list[str]
    duration_minutes: int


class DiagnosticsGrantResponse(BaseModel):
    """授权结果：生效中的窗口摘要。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: uuid.UUID
    run_id: uuid.UUID | None
    fields: list[str]
    duration_minutes: int
    expires_at: datetime | None
    status: str
    ticket: str


@router.post("/diagnostics/grant", response_model=DiagnosticsGrantResponse, status_code=201)
async def grant_diagnostics(
    req: DiagnosticsGrantRequest, current_user: CurrentUser, db: DB
) -> DiagnosticsGrantResponse:
    """为自己的 Run 授予限时诊断窗口；只能授权本人的 Run。"""

    run = await db.scalar(
        select(AgentRun).where(AgentRun.id == req.run_id, AgentRun.user_id == current_user.id)
    )
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "AGENT_RUN_NOT_FOUND", "message": "Run 不存在"},
        )
    try:
        grant = await break_glass_service.user_grant(
            db,
            current_user,
            run_id=req.run_id,
            fields=req.fields,
            duration_minutes=req.duration_minutes,
        )
    except BreakGlassError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": error.code, "message": str(error)},
        ) from error
    await db.commit()
    await db.refresh(grant)
    return DiagnosticsGrantResponse(
        id=grant.id,
        run_id=grant.run_id,
        fields=list(grant.fields or []),
        duration_minutes=grant.duration_minutes,
        expires_at=grant.expires_at,
        # status 列为 String(16)，回读可能是原始字符串；StrEnum 的 str() 即其值
        status=str(grant.status),
        ticket=grant.ticket,
    )
