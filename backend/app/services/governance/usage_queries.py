"""运营聚合查询，只返回聚合值，不携带用户正文。"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from redis.exceptions import RedisError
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
    return [{"key": str(r[0]), "tokens": int(r[1] or 0), "costCny": float(r[2] or 0)} for r in rows]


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

    data: dict[str, Any] = {
        "available": True,
        "depth": None,
        "processing": None,
        "oldestEnqueuedAt": None,
        "dlqDepth": None,
        "consumedPreviousMinute": None,
        "workerHeartbeats": {},
    }
    try:
        data["depth"] = await redis_client.llen("agent:queue")
        data["processing"] = await redis_client.llen("agent:processing")
        data["dlqDepth"] = await redis_client.llen("agent:dlq")
        heartbeats: dict[str, str] = {}
        async for key in redis_client.scan_iter(match="worker:heartbeat:*"):
            timestamp = await redis_client.get(key)
            if timestamp:
                heartbeats[key.split(":", 2)[2]] = str(timestamp)
        data["workerHeartbeats"] = heartbeats
        # 队列通过 RPUSH 入队，最早时间在列表头；旧任务无时间时保持未知。
        oldest_raw = await redis_client.lindex("agent:queue", 0)
        if oldest_raw:
            try:
                payload = json.loads(oldest_raw)
                if isinstance(payload, dict) and isinstance(payload.get("enqueued_at"), str):
                    data["oldestEnqueuedAt"] = payload["enqueued_at"]
            except (ValueError, TypeError):
                pass
        previous_minute = int(datetime.now(UTC).timestamp()) // 60 - 1
        count = await redis_client.get(f"agent:consumed:{previous_minute}")
        # 缺少完整窗口计数时保持未知，刚启动的心跳不能证明上一分钟消费为零。
        if count is not None:
            data["consumedPreviousMinute"] = int(count)
    except (RedisError, OSError, ValueError):
        data["available"] = False
    return data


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
