"""运营聚合查询：overview、成本拆分、队列与心跳、系统健康（phase-8 §4/§9）。

全部只返回聚合值或哈希/计数，不携带 prompt 正文（§4.2 红线）。
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis_client
from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.approval import ApprovalRequest
from app.models.automation import AutomationRun
from app.models.tool_runtime import ExecutionNode, ToolExecution, ToolExecutionStatus

# 成功率分子口径：终态里算成功的状态
_SUCCESS_STATES = {AgentRunStatus.succeeded}
_FAILED_STATES = {AgentRunStatus.failed, AgentRunStatus.cancelled}


async def overview(db: AsyncSession, since: datetime) -> dict[str, Any]:
    """Run/工具/审批/节点的一屏聚合（自 since 起）。"""

    now = datetime.now(UTC)
    runs = (
        await db.execute(
            select(
                func.count(),
                func.sum(case((AgentRun.status.in_(_SUCCESS_STATES), 1), else_=0)),
                func.sum(case((AgentRun.status.in_(_FAILED_STATES), 1), else_=0)),
                func.sum(AgentRun.input_tokens + AgentRun.output_tokens),
                func.sum(AgentRun.estimated_cost_cny),
                func.count(func.distinct(AgentRun.user_id)),
            ).where(AgentRun.created_at >= since)
        )
    ).one()
    total, succeeded, failed, tokens, cost_cny, active_users = runs
    tools = (
        await db.execute(
            select(
                func.count(),
                func.sum(case((ToolExecution.status == ToolExecutionStatus.succeeded, 1), else_=0)),
            )
        )
    ).one()
    approvals = (
        await db.execute(
            select(
                func.count(),
                func.avg(
                    func.extract(
                        "epoch",
                        func.coalesce(ApprovalRequest.decided_at, now) - ApprovalRequest.created_at,
                    )
                ),
            ).where(ApprovalRequest.created_at >= since)
        )
    ).one()
    nodes = (
        await db.execute(
            select(
                func.count(),
                func.sum(case((ExecutionNode.status == "online", 1), else_=0)),
            )
        )
    ).one()
    return {
        "since": since.isoformat(),
        "runs": {
            "total": int(total or 0),
            "succeeded": int(succeeded or 0),
            "failed": int(failed or 0),
            "successRate": (float(succeeded) / float(total)) if total else None,
        },
        "activeUsers": int(active_users or 0),
        "tokens": int(tokens or 0),
        "estimatedCostCny": float(cost_cny or 0),
        "toolExecutions": {
            "total": int(tools[0] or 0),
            "succeeded": int(tools[1] or 0),
        },
        "approvals": {
            "total": int(approvals[0] or 0),
            "avgWaitSeconds": float(approvals[1]) if approvals[1] is not None else None,
        },
        "nodes": {"total": int(nodes[0] or 0), "online": int(nodes[1] or 0)},
    }


async def cost_breakdown(
    db: AsyncSession,
    since: datetime,
    group_by: str,
) -> list[dict[str, Any]]:
    """按 model/user/assistant/automation 维度聚合 token 与 CNY 成本。"""

    column_map: dict[str, Any] = {
        "model": AgentRun.model,
        "user": AgentRun.user_id,
        "assistant": AgentRun.assistant_id,
    }
    if group_by == "automation":
        rows = (
            await db.execute(
                select(
                    AutomationRun.automation_id,
                    func.sum(AgentRun.input_tokens + AgentRun.output_tokens),
                    func.sum(AgentRun.estimated_cost_cny),
                )
                .join(AgentRun, AutomationRun.agent_run_id == AgentRun.id)
                .where(AgentRun.created_at >= since)
                .group_by(AutomationRun.automation_id)
            )
        ).all()
        return [
            {"key": str(r[0]), "tokens": int(r[1] or 0), "costCny": float(r[2] or 0)} for r in rows
        ]
    column = column_map.get(group_by, AgentRun.model)
    rows = (
        await db.execute(
            select(
                column,
                func.sum(AgentRun.input_tokens + AgentRun.output_tokens),
                func.sum(AgentRun.estimated_cost_cny),
            )
            .where(AgentRun.created_at >= since)
            .group_by(column)
        )
    ).all()
    return [
        {"key": str(r[0]), "tokens": int(r[1] or 0), "costCny": float(r[2] or 0)} for r in rows
    ]


async def user_usage(db: AsyncSession, user_id: uuid.UUID, since: datetime) -> dict[str, Any]:
    """用户自己的用量（today/month 两次调用同函数不同 since）。"""

    row = (
        await db.execute(
            select(
                func.count(),
                func.sum(AgentRun.input_tokens + AgentRun.output_tokens),
                func.sum(AgentRun.estimated_cost_cny),
            ).where(AgentRun.user_id == user_id, AgentRun.created_at >= since)
        )
    ).one()
    tools = (
        await db.execute(
            select(func.count()).where(
                ToolExecution.user_id == user_id, ToolExecution.created_at >= since
            )
        )
    ).scalar_one()
    return {
        "runs": int(row[0] or 0),
        "tokens": int(row[1] or 0),
        "costCny": float(row[2] or 0),
        "toolCalls": int(tools or 0),
    }


async def queue_stats() -> dict[str, Any]:
    """Agent 队列深度、最老任务年龄、DLQ 深度与 worker 心跳（Redis 读，只读）。"""

    async def _safe(fn: Any, default: Any) -> Any:
        try:
            return await fn()
        except Exception:  # noqa: BLE001 - Redis 故障时返回默认值而不是 500
            return default

    depth = await _safe(redis_client.llen("agent:queue"), 0)
    processing = await _safe(redis_client.llen("agent:processing"), 0)
    dlq_depth = await _safe(redis_client.llen("agent:dlq"), 0)
    oldest_iso: str | None = None
    heartbeats: dict[str, str] = {}
    try:
        keys = [key async for key in redis_client.scan_iter(match="worker:heartbeat:*")]
        for key in keys:
            name = key.split(":", 2)[2]
            ts = await redis_client.get(key)
            if ts:
                heartbeats[name] = str(ts)
        if depth:
            oldest_raw = await redis_client.lindex("agent:queue", -1)
            if oldest_raw:
                payload = json.loads(oldest_raw)
                enqueued = payload.get("enqueued_at")
                if enqueued:
                    oldest_iso = str(enqueued)
    except Exception:  # noqa: BLE001
        pass
    return {
        "depth": int(depth),
        "processing": int(processing),
        "oldestEnqueuedAt": oldest_iso,
        "dlqDepth": int(dlq_depth),
        "workerHeartbeats": heartbeats,
    }


async def system_health(db: AsyncSession) -> dict[str, Any]:
    """DB/Redis/队列一体化健康快照（/admin/system-health）。"""

    db_ok = "ok"
    try:
        await db.execute(select(1))
    except Exception:  # noqa: BLE001
        db_ok = "fail"
    redis_ok = "ok"
    try:
        await redis_client.ping()
    except Exception:  # noqa: BLE001
        redis_ok = "fail"
    queues = await queue_stats()
    return {"db": db_ok, "redis": redis_ok, "queues": queues}


async def audit_inc_on_record(action: str, outcome: str) -> None:
    """审计写入时的指标挂钩（audit_service.record 调用；避免循环导入放这里）。"""

    from app.services.governance.gov_metrics import GOV_AUDIT_EVENTS_TOTAL

    GOV_AUDIT_EVENTS_TOTAL.inc(action=action, outcome=outcome)


__all__ = [
    "audit_inc_on_record",
    "cost_breakdown",
    "overview",
    "queue_stats",
    "system_health",
    "user_usage",
]
