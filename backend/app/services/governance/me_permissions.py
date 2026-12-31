"""按当前用户和租户聚合授权，并复用执行面撤销逻辑。"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, String, case, cast, func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.automation import Automation, AutomationRun, AutomationStatus
from app.models.memory import Memory, MemoryStatus, MemoryStorageLocation
from app.models.tool_runtime import (
    ExecutionNode,
    ExecutionNodeStatus,
    McpServer,
    McpServerStatus,
    ResourceGrant,
    ToolConnection,
    ToolConnectionStatus,
    ToolExecution,
)
from app.models.user import User
from app.schemas.me_permissions import (
    AgentPauseResponse,
    PermissionItem,
    PermissionKind,
    PermissionsResponse,
    RevocationResponse,
    RevokeKind,
)
from app.services import mcp_management_service
from app.services.governance import audit_service
from app.services.tool_runtime_service import ToolRuntimeService, disconnect_connection, revoke_node


async def list_permissions(
    db: AsyncSession, user: User, kind: PermissionKind | None, limit: int, offset: int
) -> PermissionsResponse:
    """分页读取当前有效的授权记录，凭据、路径和记忆正文不参与投影。"""
    now = datetime.now(UTC)
    no_date = literal(None, DateTime(timezone=True))
    records = union_all(
        select(
            ResourceGrant.id.label("id"),
            literal("tool").label("kind"),
            ResourceGrant.display_name.label("name"),
            ResourceGrant.scopes.label("scopes"),
            literal("desktop").label("execution_location"),
            ResourceGrant.created_at.label("granted_at"),
            no_date.label("expires_at"),
            no_date.label("last_used_at"),
        )
        .join(ExecutionNode, ExecutionNode.id == ResourceGrant.node_id)
        .where(
            ResourceGrant.user_id == user.id,
            ResourceGrant.revoked_at.is_(None),
            ExecutionNode.user_id == user.id,
            ExecutionNode.tenant_id == user.tenant_id,
            ExecutionNode.status != ExecutionNodeStatus.revoked,
        ),
        select(
            ToolConnection.id,
            literal("connection"),
            ToolConnection.display_name,
            ToolConnection.scopes,
            literal("per_tool"),
            ToolConnection.created_at,
            no_date,
            no_date,
        )
        .join(User, User.id == ToolConnection.user_id)
        .where(
            User.id == user.id,
            User.tenant_id == user.tenant_id,
            ToolConnection.status == ToolConnectionStatus.active,
        ),
        select(
            McpServer.id,
            literal("connection"),
            McpServer.name,
            McpServer.enabled_tools,
            literal("per_tool"),
            McpServer.created_at,
            no_date,
            no_date,
        )
        .join(User, User.id == McpServer.user_id)
        .outerjoin(
            ToolConnection,
            (ToolConnection.id == McpServer.connection_id)
            & (ToolConnection.user_id == user.id)
            & (ToolConnection.status == ToolConnectionStatus.active),
        )
        .where(
            User.id == user.id,
            User.tenant_id == user.tenant_id,
            McpServer.status == McpServerStatus.active,
            (McpServer.connection_id.is_(None)) | (ToolConnection.id.is_not(None)),
        ),
        select(
            ExecutionNode.id,
            literal("device"),
            ExecutionNode.name,
            literal(["node_grants"], JSON),
            literal("desktop"),
            ExecutionNode.created_at,
            no_date,
            no_date,
        ).where(
            ExecutionNode.user_id == user.id,
            ExecutionNode.tenant_id == user.tenant_id,
            ExecutionNode.status != ExecutionNodeStatus.revoked,
        ),
        select(
            Memory.id,
            literal("memory"),
            cast(Memory.memory_type, String),
            literal(["read"], JSON),
            case(
                (Memory.storage_location == MemoryStorageLocation.local_node, "desktop"),
                else_="cloud",
            ),
            Memory.created_at,
            Memory.valid_until,
            Memory.last_used_at,
        ).where(
            Memory.user_id == user.id,
            Memory.tenant_id == user.tenant_id,
            Memory.status == MemoryStatus.active,
            (Memory.valid_from.is_(None)) | (Memory.valid_from <= now),
            (Memory.valid_until.is_(None)) | (Memory.valid_until > now),
        ),
        select(
            Automation.id,
            literal("automation"),
            Automation.name,
            literal(["automation_tools"], JSON),
            literal("per_tool"),
            Automation.created_at,
            no_date,
            no_date,
        ).where(
            Automation.user_id == user.id,
            Automation.tenant_id == user.tenant_id,
            Automation.status == AutomationStatus.active,
        ),
    ).subquery()
    counts: dict[PermissionKind, int] = {
        "tool": 0,
        "connection": 0,
        "device": 0,
        "memory": 0,
        "automation": 0,
    }
    for row in await db.execute(select(records.c.kind, func.count()).group_by(records.c.kind)):
        counts[row.kind] = int(row[1])
    statement = select(records)
    if kind is not None:
        statement = statement.where(records.c.kind == kind)
    rows = (
        await db.execute(
            statement.order_by(records.c.granted_at.desc(), records.c.kind, records.c.id)
            .limit(limit)
            .offset(offset)
        )
    ).mappings()
    items = [PermissionItem.model_validate(row) for row in rows]
    await _add_recent_uses(db, user, items)
    return PermissionsResponse(
        items=items,
        total=counts[kind] if kind is not None else sum(counts.values()),
        counts=counts,
        agent_paused=user.agent_paused,
    )


async def _add_recent_uses(db: AsyncSession, user: User, items: list[PermissionItem]) -> None:
    """仅查询当前页的最近使用摘要，不读取工具参数或运行正文。"""
    lookup: dict[tuple[str, uuid.UUID], PermissionItem] = {
        (item.kind, item.id): item for item in items
    }
    for kind, column in (
        ("connection", ToolExecution.connection_id),
        ("connection", ToolExecution.mcp_server_id),
        ("device", ToolExecution.node_id),
    ):
        ids = [item.id for item in items if item.kind == kind]
        if not ids:
            continue
        recent = (
            select(
                column.label("resource_id"),
                ToolExecution.started_at,
                ToolExecution.run_id,
                func.row_number()
                .over(
                    partition_by=column,
                    order_by=(ToolExecution.started_at.desc(), ToolExecution.id.desc()),
                )
                .label("position"),
            )
            .where(
                ToolExecution.user_id == user.id,
                ToolExecution.tenant_id == user.tenant_id,
                column.in_(ids),
                ToolExecution.started_at.is_not(None),
            )
            .subquery()
        )
        for row in await db.execute(select(recent).where(recent.c.position == 1)):
            item = lookup[(kind, row.resource_id)]
            item.last_used_at = row.started_at
            item.last_run_id = row.run_id
    automation_ids = [item.id for item in items if item.kind == "automation"]
    if automation_ids:
        recent_automation = (
            select(
                AutomationRun.automation_id,
                AutomationRun.created_at,
                AutomationRun.agent_run_id,
                func.row_number()
                .over(
                    partition_by=AutomationRun.automation_id,
                    order_by=(AutomationRun.created_at.desc(), AutomationRun.id.desc()),
                )
                .label("position"),
            )
            .where(
                AutomationRun.user_id == user.id,
                AutomationRun.tenant_id == user.tenant_id,
                AutomationRun.automation_id.in_(automation_ids),
            )
            .subquery()
        )
        for row in await db.execute(
            select(recent_automation).where(recent_automation.c.position == 1)
        ):
            item = lookup[("automation", row.automation_id)]
            item.last_used_at = row.created_at
            item.last_run_id = row.agent_run_id


async def set_agent_paused(db: AsyncSession, user: User, paused: bool) -> AgentPauseResponse:
    """保存个人暂停状态，运行时会在后续准入与步骤检查时读取。"""
    user.agent_paused = paused
    await audit_service.record(
        db,
        action="agent.pause",
        actor=user,
        resource_type="user",
        resource_id=str(user.id),
        outcome="success",
        detail={"paused": paused},
    )
    await db.commit()
    return AgentPauseResponse(agent_paused=paused)


async def revoke_all(db: AsyncSession, user: User, kind: RevokeKind) -> RevocationResponse:
    """撤销当前用户的所有连接或设备，保留逐资源审计和原有执行面清理。"""
    resources: list[tuple[str, uuid.UUID]] = []
    if kind == "connections":
        connections = (
            await db.scalars(
                select(ToolConnection)
                .join(User, User.id == ToolConnection.user_id)
                .where(
                    User.id == user.id,
                    User.tenant_id == user.tenant_id,
                    ToolConnection.status == ToolConnectionStatus.active,
                )
                .with_for_update(of=ToolConnection)
            )
        ).all()
        for connection in connections:
            await disconnect_connection(connection, db)
            resources.append(("tool_connection", connection.id))
        servers = (
            await db.scalars(
                select(McpServer)
                .join(User, User.id == McpServer.user_id)
                .where(
                    User.id == user.id,
                    User.tenant_id == user.tenant_id,
                    McpServer.status == McpServerStatus.active,
                )
                .with_for_update(of=McpServer)
            )
        ).all()
        runtime = ToolRuntimeService()
        for server in servers:
            await mcp_management_service.pause_server(runtime, server.id, user.id, db)
            resources.append(("mcp_server", server.id))
    else:
        nodes = (
            await db.scalars(
                select(ExecutionNode)
                .where(
                    ExecutionNode.user_id == user.id,
                    ExecutionNode.tenant_id == user.tenant_id,
                    ExecutionNode.status != ExecutionNodeStatus.revoked,
                )
                .with_for_update()
            )
        ).all()
        for node in nodes:
            await revoke_node(node, db)
            resources.append(("execution_node", node.id))
    for resource_type, resource_id in resources:
        await audit_service.record(
            db,
            action="connection.revoke" if kind == "connections" else "node.revoke",
            actor=user,
            resource_type=resource_type,
            resource_id=str(resource_id),
            outcome="success",
        )
    await db.commit()
    return RevocationResponse(revoked=len(resources))
