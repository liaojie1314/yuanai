"""用户控制中心的权限、紧急控制与诊断授权 API。

默认路径是用户主动授权：本人为自己的单个 Run 限时放开诊断字段，
诊断端点与 break-glass 窗口走同一消费出口，动作全部进审计。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from app.api.deps import DB, CurrentUser
from app.schemas.budget import UserBudgetResponse, UserBudgetUpdate
from app.schemas.me_permissions import (
    AgentPauseRequest,
    AgentPauseResponse,
    PermissionKind,
    PermissionsResponse,
    RevocationResponse,
    RevokeKind,
)
from app.schemas.me_usage import MeUsageResponse, UsageGroup, UsagePeriod
from app.services.governance import (
    audit_service,
    break_glass_service,
    budget_service,
    me_permissions,
    me_usage,
)
from app.services.governance.break_glass_service import BreakGlassError

router = APIRouter(prefix="/me", tags=["me"])


@router.get("/usage", response_model=MeUsageResponse)
async def get_usage(
    current_user: CurrentUser,
    db: DB,
    period: UsagePeriod = "month",
    group_by: UsageGroup = "model",
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> MeUsageResponse:
    """读取当前用户的预算窗口用量和费用分组。"""
    return await me_usage.get_usage(db, current_user, period, group_by, limit, offset)


@router.get("/budgets", response_model=UserBudgetResponse)
async def get_budgets(current_user: CurrentUser, db: DB) -> UserBudgetResponse:
    """读取本人的预算上限与软提醒阈值。"""
    return await budget_service.get_user_budget(db, current_user)


@router.put("/budgets", response_model=UserBudgetResponse)
async def update_budgets(
    request: UserBudgetUpdate, current_user: CurrentUser, db: DB
) -> UserBudgetResponse:
    """保存本人的预算配置，未给出的字段保持原值。"""
    return await budget_service.save_user_budget(db, current_user, request)


@router.get("/permissions", response_model=PermissionsResponse)
async def get_permissions(
    current_user: CurrentUser,
    db: DB,
    kind: PermissionKind | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> PermissionsResponse:
    """列出本人的授权配置与最近使用摘要。"""
    return await me_permissions.list_permissions(db, current_user, kind, limit, offset)


@router.post("/agent-pause", response_model=AgentPauseResponse)
async def update_agent_pause(
    req: AgentPauseRequest, current_user: CurrentUser, db: DB
) -> AgentPauseResponse:
    """暂停或恢复当前用户的 Agent 执行。"""
    return await me_permissions.set_agent_paused(db, current_user, req.paused)


@router.post("/revoke-all/{kind}", response_model=RevocationResponse)
async def revoke_authorizations(
    kind: RevokeKind, current_user: CurrentUser, db: DB
) -> RevocationResponse:
    """批量撤销当前用户的连接或设备。"""
    return await me_permissions.revoke_all(db, current_user, kind)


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
