"""可恢复的死信认领、确认与安全重试，不永久弹出未经处理的消息。"""

import hashlib
import json
import uuid

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis_client
from app.models.agent_run import AgentModelCall, AgentRun, AgentRunStatus
from app.models.assistant import Assistant
from app.models.audit import AuditEvent
from app.models.tool_runtime import ToolExecution
from app.models.user import User
from app.schemas.admin_dlq import DlqEntry, DlqResponse
from app.services.agent.access import is_agent_enabled_for
from app.services.agent.queue import AgentQueue
from app.services.governance import audit_service, budget_service, model_registry_service
from app.tools.builtin import build_phase6_registry
from app.tools.contracts import SideEffect, ToolRegistrationError, ToolRisk

DLQ_KEY = "agent:dlq"
PROCESSING_KEY = "agent:dlq:processing"
RETRYABLE_ERROR_CODES = {
    "MODEL_FAILED",
    "MODEL_TIMEOUT",
    "MODEL_PROVIDER_ERROR",
    "AGENT_REENQUEUE_EXCEEDED",
}
_CLAIM = """
if redis.call('get', KEYS[3]) then return 0 end
if redis.call('lpos', KEYS[2], ARGV[1]) then
    redis.call('set', KEYS[3], ARGV[2], 'EX', 60)
    return 1
end
if redis.call('lrem', KEYS[1], 1, ARGV[1]) == 0 then return 0 end
redis.call('lpush', KEYS[2], ARGV[1])
redis.call('set', KEYS[3], ARGV[2], 'EX', 60)
return 1
"""
_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""
_ACK = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('lrem', KEYS[2], 1, ARGV[2])
end
return 0
"""
_PUBLISH = """
if redis.call('set', KEYS[2], '1', 'NX') then
    redis.call('rpush', KEYS[1], ARGV[1])
    return 1
end
return 0
"""


def entry_id(raw: str | bytes) -> str:
    """载荷哈希作为稳定标识，重启或重新认领后不变化。"""
    return hashlib.sha256(raw.encode() if isinstance(raw, str) else raw).hexdigest()


def _decode(raw: str | bytes) -> dict[str, object]:
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("DLQ_PAYLOAD_INVALID")
    uuid.UUID(str(data["run_id"]))
    uuid.UUID(str(data["user_id"]))
    return data


async def list_entries(db: AsyncSession) -> DlqResponse:
    """读取主队列与 processing；故障明确报告而不是伪造空队列。"""
    items = []
    seen: set[str] = set()
    for key in (PROCESSING_KEY, DLQ_KEY):
        for raw in await redis_client.lrange(key, 0, 199):
            identifier = entry_id(raw)
            if identifier in seen:
                continue
            seen.add(identifier)
            try:
                data = _decode(raw)
                run_id = uuid.UUID(str(data["run_id"]))
                run = await db.get(AgentRun, run_id)
                state = "claimed" if key == PROCESSING_KEY else "pending"
                if run is not None and run.dlq_note:
                    state = run.dlq_note.split(":", 1)[0]
                count = data.get("requeued")
                items.append(
                    DlqEntry(
                        id=identifier,
                        run_id=run_id,
                        error_code=str(data.get("error_code", "UNKNOWN")),
                        retry_count=count if type(count) is int else None,
                        state=state,
                    )
                )
            except (KeyError, ValueError, TypeError):
                items.append(DlqEntry(id=identifier, state="invalid"))
    return DlqResponse(items=items)


async def _claim(identifier: str | None) -> tuple[str | bytes, str, str]:
    for key in (PROCESSING_KEY, DLQ_KEY):
        for raw in await redis_client.lrange(key, 0, -1):
            digest = entry_id(raw)
            if identifier is not None and digest != identifier:
                continue
            lock_key = f"{PROCESSING_KEY}:lock:{digest}"
            owner = str(uuid.uuid4())
            acquired = await redis_client.eval(
                _CLAIM, 3, DLQ_KEY, PROCESSING_KEY, lock_key, raw, owner
            )
            if acquired:
                return raw, lock_key, owner
            raise HTTPException(409, {"code": "DLQ_CLAIMED", "message": "任务正在处理"})
    raise HTTPException(404, {"code": "DLQ_EMPTY", "message": "死信不存在"})


async def safe_to_retry(db: AsyncSession, run: AgentRun) -> bool:
    """只有所有历史工具均幂等无副作用且没有未结算计费时允许新运行重试。"""
    if run.reserved_tokens or run.reserved_cost_cny:
        return False
    if (
        await db.scalar(
            select(AgentModelCall.id)
            .where(
                AgentModelCall.run_id == run.id,
                AgentModelCall.settled.is_(False),
            )
            .limit(1)
        )
        is not None
    ):
        return False
    registry = build_phase6_registry()
    for execution in await db.scalars(select(ToolExecution).where(ToolExecution.run_id == run.id)):
        try:
            spec = registry.get_spec(execution.tool_name)
        except ToolRegistrationError:
            return False
        if (
            execution.side_effect != "none"
            or execution.risk_level != "read"
            or execution.mcp_server_id is not None
            or execution.node_id is not None
            or spec.version != execution.tool_version
            or not spec.idempotent
            or spec.side_effect != SideEffect.none
            or spec.risk_level != ToolRisk.read
        ):
            return False
    return True


async def operate(
    db: AsyncSession, actor: User, identifier: str | None, *, note: str | None = None
) -> dict[str, str]:
    """认领后操作；任何异常保留 processing，重试依赖数据库唯一键避免重复执行。"""
    raw, lock_key, owner = await _claim(identifier)
    try:
        try:
            data = _decode(raw)
        except (KeyError, ValueError, TypeError) as error:
            raise HTTPException(
                409, {"code": "DLQ_PAYLOAD_INVALID", "message": "死信载荷损坏，已保留待排查"}
            ) from error
        run = await db.scalar(
            select(AgentRun)
            .where(
                AgentRun.id == uuid.UUID(str(data["run_id"])),
                AgentRun.user_id == uuid.UUID(str(data["user_id"])),
            )
            .with_for_update()
        )
        if run is None:
            raise HTTPException(404, {"code": "RUN_NOT_FOUND", "message": "运行不存在"})
        if note is not None:
            if run.dlq_note and run.dlq_note.startswith("retried:"):
                raise HTTPException(
                    409, {"code": "DLQ_ALREADY_RETRIED", "message": "该死信已生成重试运行"}
                )
            run.dlq_note = "manual_reconciliation"
            await audit_service.record(
                db,
                action="admin.dlq.manual_reconciliation",
                actor=actor,
                tenant_id=run.tenant_id,
                resource_type="agent_run",
                resource_id=str(run.id),
                detail={"note_hash": hashlib.sha256(note.encode()).hexdigest()},
            )
            await db.commit()
            return {"runId": str(run.id), "status": "manual_reconciliation"}
        replacement = await db.scalar(
            select(AgentRun).where(
                AgentRun.user_id == run.user_id,
                AgentRun.idempotency_key == f"admin-dlq:{run.id}",
            )
        )
        if replacement is not None:
            evidence = await db.scalar(
                select(AuditEvent.id)
                .where(
                    AuditEvent.action == "admin.dlq.retry",
                    AuditEvent.resource_id == str(replacement.id),
                    AuditEvent.outcome == "success",
                )
                .limit(1)
            )
            if replacement.parent_run_id != run.id or evidence is None:
                raise HTTPException(
                    409, {"code": "DLQ_IDEMPOTENCY_CONFLICT", "message": "重试标识冲突"}
                )
        if replacement is None:
            if (
                run.status != AgentRunStatus.failed
                or run.dlq_note == "manual_reconciliation"
                or str(data.get("error_code")) not in RETRYABLE_ERROR_CODES
                or run.error_code not in RETRYABLE_ERROR_CODES
                or not await safe_to_retry(db, run)
            ):
                run.dlq_note = "manual_reconciliation"
                await audit_service.record(
                    db,
                    action="admin.dlq.retry",
                    actor=actor,
                    tenant_id=run.tenant_id,
                    resource_type="agent_run",
                    resource_id=str(run.id),
                    outcome="denied",
                    detail={"code": "DLQ_NOT_RETRYABLE"},
                )
                await db.commit()
                raise HTTPException(
                    409,
                    {"code": "DLQ_NOT_RETRYABLE", "message": "副作用或计费状态不确定，须人工对账"},
                )
            user = await db.get(User, run.user_id)
            assistant = await db.get(Assistant, run.assistant_id)
            if (
                user is None
                or not user.is_active
                or user.tenant_id != run.tenant_id
                or assistant is None
                or assistant.user_id != user.id
                or assistant.tenant_id != user.tenant_id
            ):
                raise HTTPException(
                    409, {"code": "DLQ_OWNER_UNAVAILABLE", "message": "运行归属不可用"}
                )
            if not await is_agent_enabled_for(db, user):
                raise HTTPException(409, {"code": "AGENT_PAUSED", "message": "执行已暂停"})
            await budget_service.check_budget_gate(db, user)
            replacement = AgentRun(
                user_id=user.id,
                tenant_id=user.tenant_id,
                assistant_id=assistant.id,
                parent_run_id=run.id,
                conversation_id=run.conversation_id,
                goal=run.goal,
                model=run.requested_model or run.model,
                requested_model=run.requested_model or run.model,
                max_steps=run.max_steps,
                status=AgentRunStatus.queued,
                idempotency_key=f"admin-dlq:{run.id}",
            )
            await model_registry_service.prepare_run(db, replacement, user)
            db.add(replacement)
            await db.flush()
            run.dlq_note = f"retried:{replacement.id}"
            await audit_service.record(
                db,
                action="admin.dlq.retry",
                actor=actor,
                tenant_id=run.tenant_id,
                resource_type="agent_run",
                resource_id=str(replacement.id),
                detail={"source_run_id": str(run.id), "error_code": run.error_code},
            )
            # 数据库先保存 queued 真源，Redis 故障时恢复 worker 可补投。
            await db.commit()
        if replacement.status == AgentRunStatus.queued:
            await AgentQueue(redis_client).enqueue(replacement.user_id, replacement.id)
        await redis_client.eval(_ACK, 2, lock_key, PROCESSING_KEY, owner, raw)
        return {"retried": str(replacement.id)}
    finally:
        try:
            await redis_client.eval(_RELEASE, 1, lock_key, owner)
        except (RedisError, OSError):
            pass


async def publish_failed_runs(db: AsyncSession) -> int:
    """把持久化的恢复失败发布到 DLQ；Redis 丢失后可从数据库重新构建。"""
    count = 0
    for run in await db.scalars(
        select(AgentRun).where(
            AgentRun.status == AgentRunStatus.failed,
            AgentRun.error_code == "AGENT_REENQUEUE_EXCEEDED",
            AgentRun.dlq_note.in_(["pending", "manual_reconciliation"]),
        )
    ):
        raw = json.dumps(
            {
                "user_id": str(run.user_id),
                "run_id": str(run.id),
                "error_code": run.error_code,
                "requeued": run.recovery_attempts,
                "enqueued_at": run.finished_at.isoformat() if run.finished_at else None,
            },
            separators=(",", ":"),
        )
        count += int(
            await redis_client.eval(_PUBLISH, 2, DLQ_KEY, f"{DLQ_KEY}:published:{run.id}", raw)
        )
    return count
