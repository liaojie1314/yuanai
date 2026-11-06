"""平台工具熔断、MCP 管理和脱敏执行快照。"""

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.metrics import GOV_KILL_SWITCH_ACTIONS_TOTAL
from app.models.tool_runtime import McpServer, ToolExecution
from app.models.user import User
from app.schemas.admin_tools import (
    AdminExecutionSnapshot,
    AdminMcpServer,
    AdminTool,
    AdminToolsResponse,
)
from app.services import mcp_management_service
from app.services.governance import audit_service, flag_service
from app.services.tool_runtime_service import ToolRuntimeError, ToolRuntimeService
from app.tools.builtin import build_phase6_registry
from app.tools.contracts import ToolRegistrationError

runtime = ToolRuntimeService()


def _server_view(server: McpServer) -> AdminMcpServer:
    snapshot = server.schema_snapshot or {}
    tools = snapshot.get("tools", [])
    names = (
        [
            str(item["name"])
            for item in tools
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        ]
        if isinstance(tools, list)
        else []
    )
    return AdminMcpServer(
        id=server.id,
        name=server.name,
        transport=server.transport,
        status=server.status.value,
        schema_hash=server.schema_hash,
        last_verified_at=server.last_verified_at.isoformat() if server.last_verified_at else None,
        tools=names,
        enabled_tools=server.enabled_tools,
    )


async def list_tools(db: AsyncSession) -> AdminToolsResponse:
    """从真实注册表与数据库读取工具和 MCP 状态。"""
    tools = []
    for spec in build_phase6_registry().list_specs():
        disabled = await flag_service.enabled(db, f"tool.{spec.name}.disabled")
        tools.append(
            AdminTool(
                name=spec.name,
                version=spec.version,
                risk_level=spec.risk_level.value,
                side_effect=spec.side_effect.value,
                data_region=spec.data_region,
                enabled=not disabled,
            )
        )
    servers = await db.scalars(select(McpServer).order_by(McpServer.created_at.desc()).limit(200))
    return AdminToolsResponse(tools=tools, servers=[_server_view(server) for server in servers])


async def set_tool_enabled(db: AsyncSession, actor: User, name: str, enabled: bool) -> None:
    """工具启停复用实际执行门禁读取的全局 kill switch。"""
    try:
        build_phase6_registry().get_spec(name)
    except ToolRegistrationError as error:
        raise HTTPException(404, {"code": "TOOL_NOT_FOUND", "message": "工具不存在"}) from error
    await flag_service.upsert_flag(
        db,
        f"tool.{name}.disabled",
        enabled=not enabled,
        clear_fields=frozenset({"rollout_percent", "tenant_ids", "user_ids", "client_versions"}),
        updated_by=str(actor.id),
    )
    await audit_service.record(
        db,
        action="admin.tool.update",
        actor=actor,
        resource_type="tool",
        resource_id=name,
        detail={"enabled": enabled},
    )
    await db.commit()
    GOV_KILL_SWITCH_ACTIONS_TOTAL.inc(target="tool")


async def manage_server(
    db: AsyncSession,
    actor: User,
    server_id: uuid.UUID,
    action: str,
    enabled_tools: list[str] | None = None,
) -> AdminMcpServer | None:
    """通过同一 MCP 服务与属主上下文执行测试、启停或删除，并审计操作。"""
    server = await db.get(McpServer, server_id)
    if server is None:
        raise HTTPException(404, {"code": "MCP_SERVER_NOT_FOUND", "message": "连接器不存在"})
    owner = await db.get(User, server.user_id)
    if owner is None or not owner.is_active:
        raise HTTPException(409, {"code": "MCP_OWNER_UNAVAILABLE", "message": "连接器属主不可用"})
    try:
        if action == "test":
            server = await runtime.discover_mcp_server(server.id, user_id=owner.id, db=db)
        elif action == "enable":
            server = await runtime.enable_mcp_tools(
                server.id, user_id=owner.id, enabled_tools=enabled_tools or [], db=db
            )
        elif action == "disable":
            server = await mcp_management_service.pause_server(runtime, server.id, owner.id, db)
        elif action == "delete":
            await mcp_management_service.delete_server(runtime, server.id, owner.id, db)
        else:
            raise ValueError("MCP_ACTION_INVALID")
    except ToolRuntimeError as error:
        await audit_service.record_outside_transaction(
            db,
            action=f"admin.mcp.{action}",
            actor=actor,
            resource_type="mcp_server",
            resource_id=str(server_id),
            outcome="failure",
            detail={"code": str(error)},
        )
        raise HTTPException(409, {"code": str(error), "message": "连接器操作失败"}) from error
    await audit_service.record(
        db,
        action=f"admin.mcp.{action}",
        actor=actor,
        tenant_id=owner.tenant_id,
        resource_type="mcp_server",
        resource_id=str(server_id),
    )
    await db.commit()
    return None if action == "delete" else _server_view(server)


async def execution_snapshot(db: AsyncSession, execution_id: uuid.UUID) -> AdminExecutionSnapshot:
    """管理端只返回经过字段白名单筛选的执行快照。"""
    owner_id = await db.scalar(
        select(ToolExecution.user_id).where(ToolExecution.id == execution_id)
    )
    if owner_id is None:
        raise HTTPException(404, {"code": "TOOL_EXECUTION_NOT_FOUND", "message": "执行不存在"})
    execution = await mcp_management_service.get_execution(execution_id, owner_id, db)
    return AdminExecutionSnapshot(
        id=execution.id,
        tool_name=execution.tool_name,
        tool_version=execution.tool_version,
        status=execution.status.value,
        error_code=execution.error_code,
        arguments_hash=execution.arguments_hash,
        side_effect=execution.side_effect,
        execution_location=execution.execution_location,
        started_at=execution.started_at.isoformat() if execution.started_at else None,
        finished_at=execution.finished_at.isoformat() if execution.finished_at else None,
    )
