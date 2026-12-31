"""break-glass 紧急访问窗口的运营 API。

发起需运营权限点，批准与撤销需批准权限点；批准在服务层强制
security_admin 角色加有效 TOTP 码，任何失败都会留在审计链上。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, field_validator
from pydantic.alias_generators import to_camel

from app.api.deps import DB, CurrentUser, require_permission
from app.models.break_glass import BreakGlassRequest
from app.services.governance import audit_service, break_glass_service
from app.services.governance.break_glass_service import BreakGlassError
from app.services.governance.mfa_service import MfaError

router = APIRouter(prefix="/admin/break-glass", tags=["admin"])


class BreakGlassCreateRequest(BaseModel):
    """发起紧急访问窗口的请求体。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    target_user_id: uuid.UUID
    ticket: str
    reason: str
    fields: list[str]
    duration_minutes: int

    @field_validator("ticket", "reason")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        """工单号与原因不能是空白。"""

        cleaned = value.strip()
        if not cleaned:
            raise ValueError("不能为空")
        return cleaned


class BreakGlassApproveRequest(BaseModel):
    """批准请求体：必须携带当前有效 TOTP 码。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    totp_code: str


class BreakGlassRequestResponse(BaseModel):
    """授权窗口行的对外表示。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: uuid.UUID
    target_user_id: uuid.UUID
    requested_by: uuid.UUID
    ticket: str
    reason: str
    fields: list[str]
    duration_minutes: int
    run_id: uuid.UUID | None
    expires_at: datetime | None
    status: str
    approved_by: uuid.UUID | None
    decided_at: datetime | None
    mfa_verified: bool
    created_at: datetime


def _response(req: BreakGlassRequest) -> BreakGlassRequestResponse:
    """把 ORM 行映射为响应模型。"""

    return BreakGlassRequestResponse(
        id=req.id,
        target_user_id=req.target_user_id,
        requested_by=req.requested_by,
        ticket=req.ticket,
        reason=req.reason,
        fields=list(req.fields or []),
        duration_minutes=req.duration_minutes,
        run_id=req.run_id,
        expires_at=req.expires_at,
        # status 列为 String(16)，回读可能是原始字符串；StrEnum 的 str() 即其值
        status=str(req.status),
        approved_by=req.approved_by,
        decided_at=req.decided_at,
        mfa_verified=req.mfa_verified,
        created_at=req.created_at,
    )


def _map_service_error(error: BreakGlassError | MfaError) -> HTTPException:
    """服务层错误统一转 detail={"code","message"}；角色不符 403，其余 409。"""

    if isinstance(error, BreakGlassError) and error.code == "BREAK_GLASS_FORBIDDEN":
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": error.code, "message": str(error)},
        )
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"code": error.code, "message": str(error)},
    )


@router.post(
    "",
    response_model=BreakGlassRequestResponse,
    status_code=201,
    dependencies=[Depends(require_permission("admin.break_glass:request"))],
)
async def create_break_glass_request(
    req: BreakGlassCreateRequest,
    current_user: CurrentUser,
    db: DB,
) -> BreakGlassRequestResponse:
    """运营发起紧急访问请求，进入待审批状态。"""

    try:
        row = await break_glass_service.request_break_glass(
            db,
            target_user_id=req.target_user_id,
            requested_by=current_user,
            ticket=req.ticket,
            reason=req.reason,
            fields=req.fields,
            duration_minutes=req.duration_minutes,
        )
    except (BreakGlassError, MfaError) as error:
        raise _map_service_error(error) from error
    await break_glass_service.commit_and_notify(db, row)
    return _response(row)


@router.post(
    "/{request_id}/approve",
    response_model=BreakGlassRequestResponse,
    dependencies=[Depends(require_permission("admin.break_glass:approve"))],
)
async def approve_break_glass_request(
    request_id: uuid.UUID,
    req: BreakGlassApproveRequest,
    current_user: CurrentUser,
    db: DB,
) -> BreakGlassRequestResponse:
    """安全管理员携带 TOTP 码批准请求，开启限时窗口。"""

    row = await break_glass_service.get_request(db, request_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "BREAK_GLASS_NOT_FOUND", "message": "请求不存在"},
        )
    try:
        await break_glass_service.approve(db, row, current_user, req.totp_code)
    except (BreakGlassError, MfaError) as error:
        await audit_service.record_outside_transaction(
            db,
            action="break_glass.approve",
            actor=current_user,
            resource_type="break_glass_request",
            resource_id=str(request_id),
            outcome="denied",
            detail={"code": error.code},
        )
        await db.rollback()
        raise _map_service_error(error) from error
    await break_glass_service.commit_and_notify(db, row)
    return _response(row)


@router.post(
    "/{request_id}/revoke",
    response_model=BreakGlassRequestResponse,
    dependencies=[Depends(require_permission("admin.break_glass:approve"))],
)
async def revoke_break_glass_request(
    request_id: uuid.UUID,
    current_user: CurrentUser,
    db: DB,
) -> BreakGlassRequestResponse:
    """撤销待审批或生效中的窗口，立即收回诊断授权。"""

    row = await break_glass_service.get_request(db, request_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "BREAK_GLASS_NOT_FOUND", "message": "请求不存在"},
        )
    try:
        await break_glass_service.revoke(db, row, current_user)
    except BreakGlassError as error:
        await audit_service.record(
            db,
            action="break_glass.revoke",
            actor=current_user,
            resource_type="break_glass_request",
            resource_id=str(request_id),
            outcome="denied",
            detail={"code": error.code},
        )
        await break_glass_service.commit_and_notify(db)
        raise _map_service_error(error) from error
    await break_glass_service.commit_and_notify(db, row)
    return _response(row)


@router.post(
    "/{request_id}/deny",
    response_model=BreakGlassRequestResponse,
    dependencies=[Depends(require_permission("admin.break_glass:approve"))],
)
async def deny_break_glass_request(
    request_id: uuid.UUID,
    current_user: CurrentUser,
    db: DB,
) -> BreakGlassRequestResponse:
    """拒绝待审批诊断授权并通知目标用户。"""
    row = await break_glass_service.get_request(db, request_id)
    if row is None:
        raise HTTPException(
            status_code=404, detail={"code": "BREAK_GLASS_NOT_FOUND", "message": "请求不存在"}
        )
    try:
        await break_glass_service.deny(db, row, current_user)
    except BreakGlassError as error:
        await audit_service.record(
            db,
            action="break_glass.deny",
            actor=current_user,
            resource_type="break_glass_request",
            resource_id=str(request_id),
            outcome="denied",
            detail={"code": error.code},
        )
        await break_glass_service.commit_and_notify(db)
        raise _map_service_error(error) from error
    await break_glass_service.commit_and_notify(db, row)
    return _response(row)
