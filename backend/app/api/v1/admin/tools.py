"""平台工具与连接器的运营入口。"""

import uuid

from fastapi import APIRouter, Depends

from app.api.deps import DB, require_permission
from app.models.user import User
from app.schemas.admin_tools import (
    AdminExecutionSnapshot,
    AdminMcpEnable,
    AdminMcpServer,
    AdminToolPatch,
    AdminToolsResponse,
)
from app.services.governance import admin_tools

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get(
    "/tools",
    response_model=AdminToolsResponse,
    dependencies=[Depends(require_permission("admin.tools:read"))],
)
async def list_tools(db: DB) -> AdminToolsResponse:
    """查询工具和连接器。"""
    return await admin_tools.list_tools(db)


@router.patch("/tools/{name}", status_code=204)
async def patch_tool(
    name: str,
    req: AdminToolPatch,
    db: DB,
    actor: User = Depends(require_permission("admin.tools:write")),
) -> None:
    """启停平台工具。"""
    await admin_tools.set_tool_enabled(db, actor, name, req.enabled)


@router.post("/mcp-servers/{server_id}/test", response_model=AdminMcpServer)
async def test_server(
    server_id: uuid.UUID, db: DB, actor: User = Depends(require_permission("admin.tools:write"))
) -> AdminMcpServer | None:
    """测试连接并重新验证 schema。"""
    return await admin_tools.manage_server(db, actor, server_id, "test")


@router.post("/mcp-servers/{server_id}/enable", response_model=AdminMcpServer)
async def enable_server(
    server_id: uuid.UUID,
    req: AdminMcpEnable,
    db: DB,
    actor: User = Depends(require_permission("admin.tools:write")),
) -> AdminMcpServer | None:
    """启用明确选中的工具。"""
    return await admin_tools.manage_server(db, actor, server_id, "enable", req.enabled_tools)


@router.post("/mcp-servers/{server_id}/disable", response_model=AdminMcpServer)
async def disable_server(
    server_id: uuid.UUID, db: DB, actor: User = Depends(require_permission("admin.tools:write"))
) -> AdminMcpServer | None:
    """暂停连接器。"""
    return await admin_tools.manage_server(db, actor, server_id, "disable")


@router.delete("/mcp-servers/{server_id}", status_code=204)
async def delete_server(
    server_id: uuid.UUID, db: DB, actor: User = Depends(require_permission("admin.tools:write"))
) -> None:
    """删除配置并保留执行历史。"""
    await admin_tools.manage_server(db, actor, server_id, "delete")


@router.get(
    "/tool-executions/{execution_id}",
    response_model=AdminExecutionSnapshot,
    dependencies=[Depends(require_permission("admin.tools:read"))],
)
async def execution_snapshot(execution_id: uuid.UUID, db: DB) -> AdminExecutionSnapshot:
    """读取脱敏执行快照。"""
    return await admin_tools.execution_snapshot(db, execution_id)
