"""运营队列与死信操作入口，故障和业务拒绝使用稳定错误码。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from redis.exceptions import RedisError

from app.api.deps import DB, require_permission
from app.models.user import User
from app.schemas.admin_dlq import DlqResponse, ReconciliationRequest
from app.services.governance import dlq_service
from app.services.governance.budget_service import BudgetExceededError
from app.services.governance.model_registry_service import ModelGovernanceError
from app.services.governance.usage_queries import queue_stats

router = APIRouter(prefix="/admin/queues", tags=["admin"])
dlq_router = APIRouter(prefix="/admin/dlq", tags=["admin"])


class QueueStatsResponse(BaseModel):
    """队列快照保持旧 data 包装。"""

    data: dict[str, object]


@router.get("", response_model=QueueStatsResponse)
async def get_queues(
    _: User = Depends(require_permission("admin.queues:read")),
) -> QueueStatsResponse:
    """返回真实队列与消费窗口数据。"""
    return QueueStatsResponse(data=await queue_stats())


@router.get("/dlq", response_model=DlqResponse)
@dlq_router.get("", response_model=DlqResponse)
async def list_dlq(
    db: DB, _: User = Depends(require_permission("admin.queues:read"))
) -> DlqResponse:
    """返回脱敏死信列表。"""
    try:
        return await dlq_service.list_entries(db)
    except (RedisError, OSError) as error:
        raise HTTPException(
            503, {"code": "QUEUE_UNAVAILABLE", "message": "队列服务不可用"}
        ) from error


async def _operate(
    db: DB, actor: User, identifier: str | None, note: str | None = None
) -> dict[str, str]:
    try:
        return await dlq_service.operate(db, actor, identifier, note=note)
    except (RedisError, OSError) as error:
        raise HTTPException(
            503, {"code": "QUEUE_UNAVAILABLE", "message": "消息已保留，队列恢复后可继续处理"}
        ) from error
    except (BudgetExceededError, ModelGovernanceError) as error:
        code = error.code if isinstance(error, ModelGovernanceError) else "BUDGET_EXCEEDED"
        raise HTTPException(409, {"code": code, "message": "重试被当前治理策略阻止"}) from error


@router.post("/dlq/retry", status_code=202)
async def retry_dlq(
    db: DB, actor: User = Depends(require_permission("admin.dlq:operate"))
) -> dict[str, str]:
    """兼容旧的首条重试入口。"""
    return await _operate(db, actor, None)


@dlq_router.post("/{identifier}/retry", status_code=202)
async def retry_entry(
    identifier: str, db: DB, actor: User = Depends(require_permission("admin.dlq:operate"))
) -> dict[str, str]:
    """只重试指定死信，保留原始失败历史。"""
    return await _operate(db, actor, identifier)


@dlq_router.post("/{identifier}/manual-reconciliation", status_code=202)
async def reconcile_entry(
    identifier: str,
    request: ReconciliationRequest,
    db: DB,
    actor: User = Depends(require_permission("admin.dlq:operate")),
) -> dict[str, str]:
    """登记人工对账，禁止自动重放或强制成功。"""
    return await _operate(db, actor, identifier, request.note)
