"""审批、自动化与节点运营查询和正式撤销操作。"""

import uuid

from fastapi import HTTPException
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.approval import ApprovalRequest
from app.models.automation import Automation, AutomationRun
from app.models.tool_runtime import ExecutionNode
from app.models.user import User
from app.schemas.admin_operations import (
    ApprovalListResponse,
    ApprovalRow,
    AutomationListResponse,
    AutomationRow,
    NodeItem,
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
            )
            for a, runs, ok in rows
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
    return NodeListResponse(
        nodes=[
            NodeItem(
                id=n.id,
                name=n.name,
                status=n.status.value,
                last_seen_at=n.last_seen_at.isoformat() if n.last_seen_at else None,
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
