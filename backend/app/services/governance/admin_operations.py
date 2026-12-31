"""审批、自动化与节点运营查询和正式撤销操作。"""

import uuid

from fastapi import HTTPException
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.agent_run import AgentModelCall, AgentRun, AgentRunStatus
from app.models.approval import ApprovalRequest
from app.models.automation import Automation, AutomationRun
from app.models.tool_runtime import ExecutionNode, ToolExecution, ToolExecutionStatus
from app.models.user import User
from app.schemas.admin_operations import (
    ApprovalListResponse,
    ApprovalRow,
    AutomationListResponse,
    AutomationRow,
    NodeItem,
    NodeJob,
    NodeListResponse,
)
from app.services.governance import audit_service
from app.services.tool_runtime_service import revoke_node as revoke_execution_node


async def list_approvals(
    db: AsyncSession, status: str = "", limit: int = 100, offset: int = 0
) -> ApprovalListResponse:
    """分页查询跨用户脱敏审批状态。"""

    stmt = select(ApprovalRequest)
    if status:
        stmt = stmt.where(ApprovalRequest.status == status)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (
            await db.execute(
                stmt.order_by(ApprovalRequest.created_at.desc())
                .limit(min(limit, 200))
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return ApprovalListResponse(
        approvals=[
            ApprovalRow(
                id=r.id,
                user_id=r.user_id,
                tool_name=r.tool_name,
                risk_level=r.risk_level.value,
                status=r.status.value,
                created_at=r.created_at.isoformat(),
                decided_at=r.decided_at.isoformat() if r.decided_at else None,
            )
            for r in rows
        ],
        total=int(total),
    )


async def list_automations(
    db: AsyncSession, limit: int = 100, offset: int = 0
) -> AutomationListResponse:
    """聚合自动化运行数和成功数，不返回目标正文。"""

    rows = (
        await db.execute(
            select(
                Automation,
                func.count(AutomationRun.id),
                func.sum(
                    case(
                        (
                            AgentRun.status == AgentRunStatus.succeeded,
                            1,
                        ),
                        else_=0,
                    )
                ),
                func.max(AutomationRun.created_at),
                select(func.sum(AgentModelCall.cost_cny))
                .where(
                    AgentModelCall.automation_id == Automation.id, AgentModelCall.settled.is_(True)
                )
                .correlate(Automation)
                .scalar_subquery(),
            )
            .outerjoin(AutomationRun, AutomationRun.automation_id == Automation.id)
            .outerjoin(AgentRun, AutomationRun.agent_run_id == AgentRun.id)
            .group_by(Automation.id)
            .order_by(Automation.created_at.desc(), Automation.id.desc())
            .limit(min(limit, 200))
            .offset(offset)
        )
    ).all()
    return AutomationListResponse(
        automations=[
            AutomationRow(
                id=a.id,
                user_id=a.user_id,
                name=a.name,
                status=a.status.value,
                runs=int(runs or 0),
                succeeded=int(ok or 0),
                last_triggered_at=last_trigger.isoformat() if last_trigger else None,
                cost_cny=float(cost or 0),
            )
            for a, runs, ok, last_trigger, cost in rows
        ]
    )


async def list_nodes(db: AsyncSession, limit: int = 100, offset: int = 0) -> NodeListResponse:
    """返回节点脱敏连接状态。"""

    rows = (
        (
            await db.execute(
                select(ExecutionNode)
                .order_by(ExecutionNode.last_seen_at.desc().nullslast())
                .limit(min(limit, 200))
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    # 每个节点最多返回五条当前任务，同时返回总数，避免无界响应。
    ranked = (
        select(
            ToolExecution.node_id,
            ToolExecution.id,
            ToolExecution.tool_name,
            ToolExecution.status,
            func.row_number()
            .over(partition_by=ToolExecution.node_id, order_by=ToolExecution.created_at.desc())
            .label("position"),
            func.count().over(partition_by=ToolExecution.node_id).label("total"),
        )
        .join(ExecutionNode, ExecutionNode.id == ToolExecution.node_id)
        .where(
            ToolExecution.node_id.in_([node.id for node in rows]),
            ToolExecution.user_id == ExecutionNode.user_id,
            ToolExecution.tenant_id == ExecutionNode.tenant_id,
            ToolExecution.status.in_([ToolExecutionStatus.running, ToolExecutionStatus.waiting]),
        )
        .subquery()
    )
    jobs: dict[uuid.UUID, list[NodeJob]] = {}
    counts: dict[uuid.UUID, int] = {}
    for job in (await db.execute(select(ranked).where(ranked.c.position <= 5))).all():
        jobs.setdefault(job.node_id, []).append(
            NodeJob(id=job.id, tool_name=job.tool_name, status=str(job.status))
        )
        counts[job.node_id] = int(job.total)
    return NodeListResponse(
        nodes=[
            NodeItem(
                id=n.id,
                name=n.name,
                status=n.status.value,
                last_seen_at=n.last_seen_at.isoformat() if n.last_seen_at else None,
                platform=n.platform,
                app_version=n.app_version,
                protocol_version=_recorded_protocol(n),
                required_protocol_version=settings.execution_node_protocol_version,
                active_job_count=counts.get(n.id, 0),
                current_jobs=jobs.get(n.id, []),
            )
            for n in rows
        ]
    )


async def revoke_node(node_id: uuid.UUID, db: AsyncSession, actor: User) -> None:
    """复用节点协议服务清理令牌、配对和待执行任务。"""

    node = await db.get(ExecutionNode, node_id)
    if node is None:
        raise HTTPException(404, {"code": "NODE_NOT_FOUND", "message": "节点不存在"})
    await revoke_execution_node(node, db)
    await audit_service.record(
        db,
        action="admin.node.revoke",
        actor=actor,
        tenant_id=node.tenant_id,
        resource_type="execution_node",
        resource_id=str(node.id),
        outcome="success",
    )
    await db.commit()


def _recorded_protocol(node: ExecutionNode) -> str | None:
    """历史节点未持久记录协商版本时保持未知，不推断当前服务版本。"""
    version = (node.policy or {}).get("negotiated_protocol_version")
    return version if isinstance(version, str) else None
