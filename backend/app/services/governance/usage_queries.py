"""运营聚合查询，只返回聚合值，不携带用户正文。"""

from __future__ import annotations

import asyncio
import json
import shutil
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from redis.exceptions import RedisError
from sqlalchemy import Select, String, case, cast, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis_client
from app.models.agent_run import AgentModelCall, AgentRun, AgentRunStatus
from app.models.approval import ApprovalRequest
from app.models.assistant import Assistant
from app.models.automation import Automation
from app.models.file import File
from app.models.safety_event import SafetyEvent
from app.models.tool_runtime import ExecutionNode, ToolExecution, ToolExecutionStatus
from app.models.user import User

# 成功率分子口径：终态里算成功的状态
_SUCCESS_STATES = {AgentRunStatus.succeeded}
_FAILED_STATES = {AgentRunStatus.failed, AgentRunStatus.cancelled}
QUEUE_SNAPSHOT_TIMEOUT_SECONDS = 1.0


async def overview(db: AsyncSession, since: datetime) -> dict[str, Any]:
    """Run/工具/审批/节点的一屏聚合（自 since 起）。"""

    now = datetime.now(UTC)
    runs = (
        await db.execute(
            select(
                func.count(),
                func.sum(case((AgentRun.status.in_(_SUCCESS_STATES), 1), else_=0)),
                func.sum(case((AgentRun.status.in_(_FAILED_STATES), 1), else_=0)),
                func.count(func.distinct(AgentRun.user_id)),
            ).where(AgentRun.created_at >= since)
        )
    ).one()
    total, succeeded, failed, active_users = runs
    tools = (
        await db.execute(
            select(
                func.count(),
                func.sum(case((ToolExecution.status == ToolExecutionStatus.succeeded, 1), else_=0)),
            ).where(ToolExecution.created_at >= since)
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
    duration = func.extract("epoch", AgentRun.finished_at - AgentRun.started_at)
    latency = (
        await db.execute(
            select(
                func.percentile_cont(0.5).within_group(duration),
                func.percentile_cont(0.95).within_group(duration),
                func.avg(func.extract("epoch", AgentRun.started_at - AgentRun.queued_at)),
            ).where(
                AgentRun.created_at >= since,
                AgentRun.started_at.is_not(None),
            )
        )
    ).one()
    failures = (
        await db.execute(
            select(AgentRun.error_code, func.count())
            .where(
                AgentRun.created_at >= since,
                AgentRun.error_code.is_not(None),
            )
            .group_by(AgentRun.error_code)
            .order_by(func.count().desc())
            .limit(10)
        )
    ).all()
    safety = (
        await db.execute(
            select(SafetyEvent.kind, func.count())
            .where(
                SafetyEvent.created_at >= since,
            )
            .group_by(SafetyEvent.kind)
            .order_by(func.count().desc())
            .limit(10)
        )
    ).all()
    waiting_budget = await db.scalar(
        select(func.count())
        .select_from(AgentRun)
        .where(
            AgentRun.status == AgentRunStatus.waiting_budget,
        )
    )
    settled = await _ledger_totals(db, since, settled=True)
    reserved = await _ledger_totals(db, since, settled=False)
    finished = int(succeeded or 0) + int(failed or 0)
    return {
        "since": since.isoformat(),
        "runs": {
            "total": int(total or 0),
            "succeeded": int(succeeded or 0),
            "failed": int(failed or 0),
            "successRate": int(succeeded or 0) / finished if finished else None,
        },
        "activeUsers": int(active_users or 0),
        "tokens": settled[0],
        "estimatedCostCny": float(settled[1]),
        "reservedTokens": reserved[0],
        "reservedCostCny": float(reserved[1]),
        "source": "database",
        "failureHotspots": [{"code": code, "count": count} for code, count in failures],
        "safetyEvents": [{"kind": kind, "count": count} for kind, count in safety],
        "waitingBudget": int(waiting_budget or 0),
        "latency": {
            "p50Seconds": float(latency[0]) if latency[0] is not None else None,
            "p95Seconds": float(latency[1]) if latency[1] is not None else None,
            "averageQueueSeconds": float(latency[2]) if latency[2] is not None else None,
        },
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


async def _ledger_totals(
    db: AsyncSession, since: datetime, *, settled: bool, user_id: uuid.UUID | None = None
) -> tuple[int, Decimal]:
    """消费与未结算预留分别取独立账本，业务记录删除不改写历史消费。"""
    statement = select(func.sum(AgentModelCall.tokens), func.sum(AgentModelCall.cost_cny)).where(
        AgentModelCall.created_at >= since,
        AgentModelCall.settled.is_(settled),
    )
    if user_id is not None:
        statement = statement.where(AgentModelCall.user_id == user_id)
    row = (await db.execute(statement)).one()
    return int(row[0] or 0), Decimal(row[1] or 0)


def cost_breakdown_query(
    since: datetime, group_by: str, *, user: User | None = None
) -> Select[Any]:
    """共用已结算账本查询，个人投影只关联同一所有者与租户的资源名称。"""
    column_map = {
        "model": AgentModelCall.model_key,
        "user": AgentModelCall.user_id,
        "assistant": AgentModelCall.assistant_id,
        "automation": AgentModelCall.automation_id,
    }
    column = column_map.get(group_by, AgentModelCall.model_key)
    label = {
        "model": AgentModelCall.model_key,
        "user": User.username,
        "assistant": Assistant.name,
        "automation": Automation.name,
    }.get(group_by, AgentModelCall.model_key)
    statement = select(
        cast(column, String).label("key"),
        label.label("label"),
        func.sum(AgentModelCall.tokens).label("tokens"),
        func.sum(AgentModelCall.cost_cny).label("cost_cny"),
    ).select_from(AgentModelCall)
    if group_by == "user":
        statement = statement.outerjoin(User, User.id == AgentModelCall.user_id)
    elif group_by == "assistant":
        condition = (Assistant.id == AgentModelCall.assistant_id) & (
            Assistant.user_id == AgentModelCall.user_id
        )
        if user is not None:
            condition = condition & (Assistant.tenant_id == user.tenant_id)
        statement = statement.outerjoin(Assistant, condition)
    elif group_by == "automation":
        condition = (Automation.id == AgentModelCall.automation_id) & (
            Automation.user_id == AgentModelCall.user_id
        )
        if user is not None:
            condition = condition & (Automation.tenant_id == user.tenant_id)
        statement = statement.outerjoin(Automation, condition)
    if user is not None:
        statement = statement.where(AgentModelCall.user_id == user.id)
    return statement.where(
        AgentModelCall.created_at >= since, AgentModelCall.settled.is_(True)
    ).group_by(column, label)


async def cost_breakdown(db: AsyncSession, since: datetime, group_by: str) -> list[dict[str, Any]]:
    """后台保持既有数字响应，个人接口由独立 schema 保留十进制金额。"""
    rows = (await db.execute(cost_breakdown_query(since, group_by))).all()
    return [
        {
            "key": str(row[0]) if row[0] is not None else "unattributed",
            "label": str(row[1]) if row[1] is not None else None,
            "tokens": int(row[2] or 0),
            "costCny": float(row[3] or 0),
        }
        for row in rows
    ]


async def user_usage(db: AsyncSession, user: User, since: datetime) -> dict[str, Any]:
    """用户自己的用量（today/month 两次调用同函数不同 since）。"""

    row = (
        await db.execute(
            select(
                func.count(),
            ).where(
                AgentRun.user_id == user.id,
                AgentRun.tenant_id == user.tenant_id,
                AgentRun.created_at >= since,
            )
        )
    ).one()
    tools = (
        await db.execute(
            select(func.count()).where(
                ToolExecution.user_id == user.id,
                ToolExecution.tenant_id == user.tenant_id,
                ToolExecution.created_at >= since,
            )
        )
    ).scalar_one()
    storage_bytes = await db.scalar(
        select(func.coalesce(func.sum(File.size_bytes), 0)).where(
            File.user_id == user.id, File.tenant_id == user.tenant_id
        )
    )
    settled = await _ledger_totals(db, since, settled=True, user_id=user.id)
    reserved = await _ledger_totals(db, since, settled=False, user_id=user.id)
    return {
        "runs": int(row[0] or 0),
        "tokens": settled[0],
        "costCny": settled[1],
        "reservedTokens": reserved[0],
        "reservedCostCny": reserved[1],
        "toolCalls": int(tools or 0),
        "storageBytes": int(storage_bytes or 0),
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
        async with asyncio.timeout(QUEUE_SNAPSHOT_TIMEOUT_SECONDS):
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
        return {
            "available": False,
            "depth": None,
            "processing": None,
            "dlqDepth": None,
            "oldestEnqueuedAt": None,
            "consumedPreviousMinute": None,
            "workerHeartbeats": {},
        }
    return data


async def system_health(db: AsyncSession) -> dict[str, Any]:
    """DB/Redis/队列一体化健康快照（/admin/system-health）。"""

    db_ok = "ok"
    try:
        async with asyncio.timeout(1):
            await db.execute(select(1))
    except (SQLAlchemyError, OSError, TimeoutError):
        db_ok = "fail"
    redis_ok = "ok"
    try:
        async with asyncio.timeout(1):
            await redis_client.ping()
    except (RedisError, OSError, TimeoutError):
        redis_ok = "fail"
    queues = await queue_stats()
    names = (
        "agent_worker",
        "recovery_worker",
        "memory_worker",
        "automation_scheduler",
        "node_sweeper",
    )
    workers = {name: "ok" if name in queues["workerHeartbeats"] else "missing" for name in names}
    disk = None
    try:
        usage = shutil.disk_usage(".")
        disk = {"totalBytes": usage.total, "usedBytes": usage.used, "freeBytes": usage.free}
    except OSError:
        pass
    healthy = (
        db_ok == "ok"
        and redis_ok == "ok"
        and queues["available"]
        and disk is not None
        and disk["freeBytes"] > 0
        and all(status == "ok" for status in workers.values())
    )
    return {
        "status": "ok" if healthy else "degraded",
        "db": db_ok,
        "redis": redis_ok,
        "queues": queues,
        "workers": workers,
        "disk": disk,
        "source": "database_and_redis",
    }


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
