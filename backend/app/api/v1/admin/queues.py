"""运营后台队列与 DLQ（phase-8 §4.4）。"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from app.api.deps import DB, require_permission
from app.core.redis import redis_client
from app.models.user import User
from app.services.governance import audit_service
from app.services.governance.usage_queries import queue_stats

router = APIRouter(prefix="/admin/queues", tags=["admin"])


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class QueueStatsResponse(_CamelModel):
    data: dict[str, Any]


class DlqEntry(_CamelModel):
    """死信项：载荷原文与错误码；副作用未知项只允许人工对账。"""

    payload: str
    error_code: str | None


class DlqResponse(_CamelModel):
    items: list[DlqEntry]


# 无副作用错误码白名单：仅模型/上游类失败允许自动重放（phase-8 §4.4）
RETRYABLE_ERROR_CODES = {"MODEL_FAILED", "MODEL_TIMEOUT", "MODEL_PROVIDER_ERROR"}


@router.get("", response_model=QueueStatsResponse)
async def get_queues(
    _: User = Depends(require_permission("admin.queues:read")),
) -> QueueStatsResponse:
    """队列深度、最老任务、DLQ 深度与 worker 心跳。"""

    return QueueStatsResponse(data=await queue_stats())


@router.get("/dlq", response_model=DlqResponse)
async def list_dlq(
    _: User = Depends(require_permission("admin.queues:read")),
) -> DlqResponse:
    try:
        raw = await redis_client.lrange("agent:dlq", 0, 199)
    except Exception:  # noqa: BLE001 - Redis 故障返回空表而不是 500
        raw = []
    items = []
    for entry in raw:
        try:
            code = str(json.loads(str(entry)).get("error_code"))
        except Exception:  # noqa: BLE001 - 畸形载荷按未知处理
            code = None
        items.append(DlqEntry(payload=str(entry), error_code=code))
    return DlqResponse(items=items)


@router.post("/dlq/retry", status_code=202)
async def retry_dlq(
    db: DB,
    actor: User = Depends(require_permission("admin.dlq:operate")),
) -> dict[str, Any]:
    """重放 DLQ 首条；仅无副作用错误码放行，其余 409 走人工对账。"""

    from app.services.agent.queue import AgentQueue

    raw = await redis_client.lpop("agent:dlq")
    if raw is None:
        raise HTTPException(404, {"code": "DLQ_EMPTY", "message": "死信队列为空"})
    payload = json.loads(str(raw))
    error_code = str(payload.get("error_code", ""))
    if error_code not in RETRYABLE_ERROR_CODES:
        await redis_client.rpush("agent:dlq", str(raw))
        raise HTTPException(
            409,
            {
                "code": "DLQ_NOT_RETRYABLE",
                "message": "副作用状态未知的失败须走人工对账（manual_reconciliation）",
            },
        )
    run_id = uuid.UUID(str(payload["run_id"]))
    user_id = uuid.UUID(str(payload["user_id"]))
    await AgentQueue(redis_client).enqueue(user_id, run_id)
    await audit_service.record(
        db,
        action="admin.dlq.retry",
        actor=actor,
        tenant_id=actor.tenant_id,
        resource_type="agent_run",
        resource_id=str(run_id),
        outcome="success",
        detail={"error_code": error_code},
    )
    await db.commit()
    return {"retried": str(run_id)}
