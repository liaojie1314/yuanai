"""用户控制中心的诊断授权 API。

默认路径是用户主动授权：本人为自己的单个 Run 限时放开诊断字段，
诊断端点与 break-glass 窗口走同一消费出口，动作全部进审计。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from app.api.deps import DB, CurrentUser
from app.services.governance import audit_service, break_glass_service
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

    try:
        grant = await break_glass_service.user_grant(
            db,
            current_user,
            run_id=req.run_id,
            fields=req.fields,
            duration_minutes=req.duration_minutes,
        )
    except BreakGlassError as error:
        await audit_service.record(
            db,
            action="diagnostics.grant",
            actor=current_user,
            resource_type="agent_run",
            resource_id=str(req.run_id),
            outcome="denied",
            detail={"code": error.code},
        )
        await break_glass_service.commit_and_notify(db)
        raise HTTPException(
            status_code=404 if error.code == "AGENT_RUN_NOT_FOUND" else 422,
            detail={"code": error.code, "message": str(error)},
        ) from error
    await break_glass_service.commit_and_notify(db, grant)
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


@router.post("/diagnostics/{grant_id}/revoke", response_model=DiagnosticsGrantResponse)
async def revoke_diagnostics(
    grant_id: uuid.UUID,
    current_user: CurrentUser,
    db: DB,
) -> DiagnosticsGrantResponse:
    """用户随时撤销自己的诊断授权，不暴露他人的授权标识。"""
    grant = await break_glass_service.get_owned_request(db, grant_id, current_user)
    if grant is None:
        raise HTTPException(
            status_code=404, detail={"code": "BREAK_GLASS_NOT_FOUND", "message": "授权不存在"}
        )
    try:
        await break_glass_service.revoke(db, grant, current_user)
    except BreakGlassError as error:
        await audit_service.record(
            db,
            action="break_glass.revoke",
            actor=current_user,
            resource_type="break_glass_request",
            resource_id=str(grant_id),
            outcome="denied",
            detail={"code": error.code},
        )
        await break_glass_service.commit_and_notify(db)
        raise HTTPException(
            status_code=409, detail={"code": error.code, "message": str(error)}
        ) from error
    await break_glass_service.commit_and_notify(db, grant)
    return DiagnosticsGrantResponse(
        id=grant.id,
        run_id=grant.run_id,
        fields=grant.fields,
        duration_minutes=grant.duration_minutes,
        expires_at=grant.expires_at,
        status=str(grant.status),
        ticket=grant.ticket,
    )
