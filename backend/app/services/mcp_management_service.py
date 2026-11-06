"""MCP 控制和执行快照的统一属主校验服务，供用户与运营入口复用。"""

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tool_runtime import McpServer, McpServerStatus, ToolExecution
from app.models.user import User
from app.services.tool_runtime_service import ToolRuntimeService


async def pause_server(
    runtime: ToolRuntimeService, server_id: uuid.UUID, user_id: uuid.UUID, db: AsyncSession
) -> McpServer:
    """暂停已验证归属的 MCP Server，事务由调用方统一提交。"""
    server = await runtime.get_mcp_server(server_id, user_id=user_id, db=db)
    server.status = McpServerStatus.paused
    await db.flush()
    return server


async def delete_server(
    runtime: ToolRuntimeService, server_id: uuid.UUID, user_id: uuid.UUID, db: AsyncSession
) -> None:
    """删除 MCP 配置，已有执行快照由外键 SET NULL 保留。"""
    server = await runtime.get_mcp_server(server_id, user_id=user_id, db=db)
    await db.delete(server)
    await db.flush()


async def get_execution(
    execution_id: uuid.UUID, user_id: uuid.UUID, db: AsyncSession
) -> ToolExecution:
    """只允许查询指定属主的执行快照。"""
    execution = await db.scalar(
        select(ToolExecution)
        .join(User, User.id == ToolExecution.user_id)
        .where(
            ToolExecution.id == execution_id,
            ToolExecution.user_id == user_id,
            ToolExecution.tenant_id == User.tenant_id,
        )
    )
    if execution is None:
        raise HTTPException(404, "TOOL_EXECUTION_NOT_FOUND")
    return execution
