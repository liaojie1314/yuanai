"""运营诊断与安全步骤重试的薄路由。"""

import uuid

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import DB, CurrentUser, require_permission
from app.schemas.governance_diagnostics import DiagnosticResponse, RetryResponse
from app.services.governance import audit_service, diagnostics_service
from app.services.governance.budget_service import BudgetExceededError
from app.services.governance.model_registry_service import ModelGovernanceError
from app.services.tool_runtime_service import ToolRuntimeError

router = APIRouter(prefix="/admin/agent-runs", tags=["admin"])


@router.get(
    "/{run_id}/diagnostic",
    response_model=DiagnosticResponse,
    response_model_exclude_none=True,
    dependencies=[Depends(require_permission("diag.run:read"))],
)
async def get_run_diagnostic(
    run_id: uuid.UUID, current_user: CurrentUser, db: DB
) -> DiagnosticResponse:
    """读取授权服务构造且已审计的诊断快照。"""
    try:
        return await diagnostics_service.get_diagnostic(db, run_id, current_user)
    except LookupError as error:
        raise HTTPException(
            status_code=404, detail={"code": str(error), "message": "Run 不存在"}
        ) from error


@router.post(
    "/{run_id}/steps/{sequence}/retry",
    response_model=RetryResponse,
    status_code=202,
    dependencies=[Depends(require_permission("admin.dlq:operate"))],
)
async def retry_failed_step(
    run_id: uuid.UUID, sequence: int, current_user: CurrentUser, db: DB
) -> RetryResponse:
    """仅在新运行中执行经过合同验证的原只读步骤。"""
    try:
        return await diagnostics_service.retry_step(db, run_id, sequence, current_user)
    except LookupError as error:
        raise HTTPException(
            status_code=404, detail={"code": str(error), "message": "运行或步骤不存在"}
        ) from error
    except (
        diagnostics_service.DiagnosticRetryError,
        BudgetExceededError,
        ModelGovernanceError,
        ToolRuntimeError,
    ) as error:
        code = getattr(error, "code", None) or (
            "BUDGET_EXCEEDED" if isinstance(error, BudgetExceededError) else str(error)
        )
        await audit_service.record_outside_transaction(
            db,
            action="admin.run.retry",
            actor=current_user,
            resource_type="agent_run",
            resource_id=str(run_id),
            outcome="denied",
            detail={"code": code},
        )
        await db.rollback()
        raise HTTPException(
            status_code=409, detail={"code": code, "message": "该步骤不能安全重试"}
        ) from error
