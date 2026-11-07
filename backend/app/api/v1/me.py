"""用户控制中心的权限、紧急控制与诊断授权 API。

默认路径是用户主动授权：本人为自己的单个 Run 限时放开诊断字段，
诊断端点与 break-glass 窗口走同一消费出口，动作全部进审计。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from app.api.deps import DB, CurrentUser
from app.schemas.budget import UserBudgetResponse, UserBudgetUpdate
from app.schemas.data_rights import (
    DataDeleteRequest,
    DataJobPage,
    DataJobResponse,
    DataRetentionResponse,
    DataRetentionUpdate,
    LocalNodePage,
    LocalPurgeRequest,
)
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
    data_rights,
    me_permissions,
    me_usage,
)
from app.services.governance.break_glass_service import BreakGlassError
from app.services.governance.data_deletion import DataRightsError

router = APIRouter(prefix="/me", tags=["me"])


def _data_error(error: DataRightsError) -> HTTPException:
    return HTTPException(error.status_code, {"code": error.code, "message": error.code})


@router.post("/data/export", response_model=DataJobResponse, status_code=202)
async def request_export(current_user: CurrentUser, db: DB) -> DataJobResponse:
    """受理本人七类数据的异步导出。"""
    try:
        return await data_rights.request_job(db, current_user, "export")
    except DataRightsError as error:
        raise _data_error(error) from error


@router.get("/data/export/{job_id}", response_model=DataJobResponse)
async def export_status(job_id: uuid.UUID, current_user: CurrentUser, db: DB) -> DataJobResponse:
    """查询本人的导出任务，不返回包内正文。"""
    try:
        return data_rights.job_response(await data_rights.get_job(db, current_user, job_id))
    except DataRightsError as error:
        raise _data_error(error) from error


@router.get("/data/export/{job_id}/download")
async def export_download(job_id: uuid.UUID, current_user: CurrentUser, db: DB) -> JSONResponse:
    """经所有权校验后下载完整数据，禁止中间缓存保存。"""
    try:
        payload = await data_rights.download_export(db, current_user, job_id)
    except DataRightsError as error:
        raise _data_error(error) from error
    return JSONResponse(
        payload,
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="yuanai-data-{job_id}.json"',
        },
    )


@router.post("/data/delete", response_model=DataJobResponse, status_code=202)
async def request_delete(
    req: DataDeleteRequest, current_user: CurrentUser, db: DB
) -> DataJobResponse:
    """明确确认后异步删除指定数据类型或账户。"""
    try:
        return await data_rights.request_job(db, current_user, "delete", req.scope)
    except DataRightsError as error:
        raise _data_error(error) from error


@router.get("/data/jobs", response_model=DataJobPage)
async def list_data_jobs(
    current_user: CurrentUser,
    db: DB,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> DataJobPage:
    """读取本人持久化的数据任务历史。"""
    return await data_rights.list_jobs(db, current_user, limit, offset)


@router.get("/data/jobs/{job_id}", response_model=DataJobResponse)
async def data_job_status(job_id: uuid.UUID, current_user: CurrentUser, db: DB) -> DataJobResponse:
    """读取本人数据任务的真实进度。"""
    try:
        return data_rights.job_response(await data_rights.get_job(db, current_user, job_id))
    except DataRightsError as error:
        raise _data_error(error) from error


@router.get("/data/jobs/{job_id}/receipt", response_model=DataJobResponse)
async def account_deletion_receipt(
    job_id: uuid.UUID,
    db: DB,
    token: Annotated[str, Header(alias="X-Data-Receipt", min_length=20, max_length=200)],
) -> DataJobResponse:
    """注销后仅以专用回执凭据查看该任务，不接受其访问其他用户资源。"""
    try:
        return await data_rights.read_receipt(db, job_id, token)
    except DataRightsError as error:
        raise _data_error(error) from error


@router.post("/data/jobs/{job_id}/retry", response_model=DataJobResponse)
async def retry_data_job(job_id: uuid.UUID, current_user: CurrentUser, db: DB) -> DataJobResponse:
    """恢复本人失败任务的未完成部分。"""
    try:
        return await data_rights.retry_job(db, current_user, job_id)
    except DataRightsError as error:
        raise _data_error(error) from error


@router.get("/retention", response_model=DataRetentionResponse)
async def get_data_retention(current_user: CurrentUser, db: DB) -> DataRetentionResponse:
    """读取数据保留策略和最近执行结果。"""
    return await data_rights.get_retention(db, current_user)


@router.put("/retention", response_model=DataRetentionResponse)
async def update_data_retention(
    req: DataRetentionUpdate, current_user: CurrentUser, db: DB
) -> DataRetentionResponse:
    """保存会话、截图、工具日志与产物保留天数。"""
    try:
        return await data_rights.save_retention(db, current_user, req)
    except DataRightsError as error:
        raise _data_error(error) from error


@router.get("/nodes", response_model=LocalNodePage)
async def get_local_nodes(
    current_user: CurrentUser,
    db: DB,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> LocalNodePage:
    """列出保存本机数据的节点、实际在线状态和可核实占用。"""
    return await data_rights.list_nodes(db, current_user, limit, offset)


@router.post("/nodes/{node_id}/purge-local", response_model=DataJobResponse, status_code=202)
async def purge_local_node(
    node_id: uuid.UUID, req: LocalPurgeRequest, current_user: CurrentUser, db: DB
) -> DataJobResponse:
    """向指定在线节点发起逐条清除，进度等待真实节点确认。"""
    try:
        return await data_rights.request_job(db, current_user, "purge_local", "memories", node_id)
    except DataRightsError as error:
        raise _data_error(error) from error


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
