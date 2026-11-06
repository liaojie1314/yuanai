"""平台工具与 MCP 运营共用正式服务并保留脱敏执行历史。"""

import uuid

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tool_runtime import (
    McpServer,
    McpServerStatus,
    ToolConnection,
    ToolConnectionKind,
    ToolExecution,
    ToolExecutionStatus,
)
from app.models.user import User
from app.services.governance import admin_tools, flag_service
from app.services.tool_runtime_service import ToolRuntimeService


async def test_platform_switch_reaches_runtime_gate(
    db: AsyncSession, admin_user: User, test_user: User
) -> None:
    """后台控制使用执行门禁实际消费的同一工具开关。"""
    await admin_tools.set_tool_enabled(db, admin_user, "calculate", False)
    assert await flag_service.is_tool_disabled(db, "calculate", test_user)
    rows = await admin_tools.list_tools(db)
    assert next(tool for tool in rows.tools if tool.name == "calculate").enabled is False
    await admin_tools.set_tool_enabled(db, admin_user, "calculate", True)
    assert not await flag_service.is_tool_disabled(db, "calculate", test_user)


async def test_mcp_pause_enable_delete_and_snapshot_preserve_history(
    db: AsyncSession, admin_user: User, test_user: User
) -> None:
    """运营复用属主服务启停，删除连接器不删除已有执行快照。"""
    server = McpServer(
        user_id=test_user.id,
        name="合成连接器",
        status=McpServerStatus.active,
        schema_hash="a" * 64,
        schema_snapshot={"tools": [{"name": "lookup"}]},
        enabled_tools=["lookup"],
        endpoint_url="https://example.com/mcp?token=secret",
    )
    db.add(server)
    await db.flush()
    execution = ToolExecution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        mcp_server_id=server.id,
        tool_name="lookup",
        tool_version="1",
        execution_location="cloud",
        risk_level="read",
        side_effect="none",
        arguments_hash="b" * 64,
        arguments_preview={"secret": "hidden"},
        error_message="hidden error",
        status=ToolExecutionStatus.failed,
    )
    db.add(execution)
    await db.commit()
    paused = await admin_tools.manage_server(db, admin_user, server.id, "disable")
    assert paused is not None and paused.status == "paused"
    enabled = await admin_tools.manage_server(db, admin_user, server.id, "enable", ["lookup"])
    assert enabled is not None and enabled.enabled_tools == ["lookup"]
    assert "secret" not in enabled.model_dump_json()
    snapshot = await admin_tools.execution_snapshot(db, execution.id)
    assert "hidden" not in snapshot.model_dump_json()
    assert "arguments_preview" not in snapshot.model_dump()
    await admin_tools.manage_server(db, admin_user, server.id, "delete")
    await db.refresh(execution)
    assert execution.mcp_server_id is None
    assert execution.status == ToolExecutionStatus.failed


async def test_mcp_test_consumes_real_runtime_discovery_contract(
    db: AsyncSession, admin_user: User, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """在 HTTP transport 边界返回合成远端 schema，由正式发现服务校验保存。"""
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"tools": [{"name": "lookup", "inputSchema": {"type": "object"}}]},
            },
        )

    runtime = ToolRuntimeService(mcp_transport=httpx.MockTransport(respond))
    monkeypatch.setattr(admin_tools, "runtime", runtime)
    connection = ToolConnection(
        user_id=test_user.id,
        kind=ToolConnectionKind.mcp_http,
        provider="test",
        display_name="合成连接",
        scopes=[],
    )
    db.add(connection)
    await db.flush()
    server = McpServer(
        user_id=test_user.id,
        connection_id=connection.id,
        name="合成连接器",
        endpoint_url="https://example.com/mcp",
    )
    db.add(server)
    await db.commit()
    result = await admin_tools.manage_server(db, admin_user, server.id, "test")
    assert result is not None and result.tools == ["lookup"]
    assert result.last_verified_at is not None
    assert calls == ["/mcp"]


@pytest.mark.parametrize("method", ["POST", "DELETE"])
async def test_user_mcp_missing_resource_is_404(
    client: AsyncClient, auth_headers: dict[str, str], method: str
) -> None:
    """归属服务的未找到异常由普通用户路由映射为 404。"""
    path = f"/api/v1/mcp-servers/{uuid.uuid4()}" + ("/pause" if method == "POST" else "")
    response = await client.request(method, path, headers=auth_headers)
    assert response.status_code == 404


async def test_admin_switch_blocks_real_user_execution_and_snapshot_is_redacted(
    client: AsyncClient,
    auth_headers: dict[str, str],
    operator_auth_headers: dict[str, str],
) -> None:
    """后台 HTTP 开关立即作用于真实用户工具入口，恢复后仅公开脱敏快照。"""
    paused = await client.patch(
        "/api/v1/admin/tools/calculate", json={"enabled": False}, headers=operator_auth_headers
    )
    assert paused.status_code == 204
    denied = await client.post(
        "/api/v1/tool-executions",
        json={"tool_name": "calculate", "arguments": {"expression": "2 + 3"}},
        headers=auth_headers,
    )
    assert denied.status_code == 422, denied.text
    enabled = await client.patch(
        "/api/v1/admin/tools/calculate", json={"enabled": True}, headers=operator_auth_headers
    )
    assert enabled.status_code == 204
    executed = await client.post(
        "/api/v1/tool-executions",
        json={"tool_name": "calculate", "arguments": {"expression": "2 + 3"}},
        headers=auth_headers,
    )
    assert executed.status_code == 202, executed.text
    assert executed.json()["status"] == "succeeded"
    snapshot = await client.get(
        f"/api/v1/admin/tool-executions/{executed.json()['id']}", headers=operator_auth_headers
    )
    assert snapshot.status_code == 200
    assert snapshot.json()["argumentsHash"]
    assert "2 + 3" not in snapshot.text
    assert "resultJson" not in snapshot.json()


async def test_admin_session_returns_real_permission_set(
    client: AsyncClient, operator_auth_headers: dict[str, str]
) -> None:
    """独立后台导航取后端权限，运营角色不能得到安全审批权限。"""
    response = await client.get("/api/v1/admin/session", headers=operator_auth_headers)
    assert response.status_code == 200
    assert response.json()["role"] == "operator"
    assert "admin.tools:write" in response.json()["permissions"]
    assert "admin.break_glass:approve" not in response.json()["permissions"]


async def test_admin_mcp_http_workflow_uses_selected_schema_tools(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_auth_headers: dict[str, str],
) -> None:
    """实际后台接口完成暂停、显式启用和删除，返回脱敏 camelCase 合同。"""
    server = McpServer(
        user_id=test_user.id,
        name="合成连接器",
        status=McpServerStatus.active,
        schema_hash="a" * 64,
        schema_snapshot={"tools": [{"name": "lookup"}]},
        enabled_tools=["lookup"],
    )
    db.add(server)
    await db.commit()
    base = f"/api/v1/admin/mcp-servers/{server.id}"
    paused = await client.post(base + "/disable", headers=operator_auth_headers)
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"
    forbidden = await client.post(
        base + "/enable", json={"enabledTools": ["unverified"]}, headers=operator_auth_headers
    )
    assert forbidden.status_code == 409
    enabled = await client.post(
        base + "/enable", json={"enabledTools": ["lookup"]}, headers=operator_auth_headers
    )
    assert enabled.status_code == 200
    assert enabled.json()["enabledTools"] == ["lookup"]
    assert "endpointUrl" not in enabled.json()
    assert (await client.delete(base, headers=operator_auth_headers)).status_code == 204


async def test_snapshot_rejects_mismatched_tenant_in_both_entrypoints(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    admin_user: User,
    auth_headers: dict[str, str],
    operator_auth_headers: dict[str, str],
) -> None:
    """即使 user_id 匹配，错租户构造行也不能从用户或后台快照读取。"""
    execution = ToolExecution(
        user_id=test_user.id,
        tenant_id=admin_user.tenant_id,
        tool_name="calculate",
        tool_version="1.0.0",
        execution_location="cloud",
        risk_level="read",
        side_effect="none",
        arguments_hash="a" * 64,
        status=ToolExecutionStatus.failed,
    )
    db.add(execution)
    await db.commit()
    for path, headers in (
        (f"/api/v1/tool-executions/{execution.id}", auth_headers),
        (f"/api/v1/admin/tool-executions/{execution.id}", operator_auth_headers),
    ):
        response = await client.get(path, headers=headers)
        assert response.status_code == 404, response.text


async def test_catalog_keeps_authoritative_or_unknown_region(db: AsyncSession) -> None:
    """工具地区只读真实代码元数据，未知值原样保留为 null。"""
    from app.tools.builtin import build_phase6_registry

    catalog = await admin_tools.list_tools(db)
    specs = {spec.name: spec for spec in build_phase6_registry().list_specs()}
    assert all(tool.data_region == specs[tool.name].data_region for tool in catalog.tools)
    assert "dataRegion" in catalog.tools[0].model_dump(by_alias=True)
