"""用户权限总览、个人暂停与批量撤销的真实数据库合同。"""

import base64
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.assistant import Assistant
from app.models.audit import AuditEvent
from app.models.automation import Automation, AutomationRun
from app.models.memory import Memory, MemoryStatus, MemoryType
from app.models.tool_runtime import (
    ExecutionNode,
    ExecutionNodeStatus,
    McpServer,
    McpServerStatus,
    ResourceGrant,
    ResourceGrantKind,
    ToolConnection,
    ToolConnectionKind,
    ToolConnectionStatus,
    ToolExecution,
    ToolExecutionStatus,
)
from app.models.user import User
from app.services.tool_runtime_service import (
    ToolRuntimeError,
    ToolRuntimeService,
    create_node_token,
)


async def test_permissions_empty_state_and_authentication(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """空账户有明确空态，未认证调用不能获得权限信息。"""
    response = await client.get("/api/v1/me/permissions", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["total"] == 0
    assert response.json()["agentPaused"] is False
    assert (await client.get("/api/v1/me/permissions")).status_code in (401, 403)


async def test_permissions_only_include_owned_authorizations(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    auth_headers: dict[str, str],
) -> None:
    """分页与分类保留所有者隔离，响应不包含凭据、路径或任意连接元数据。"""
    for owner in (test_user, operator_user):
        node = ExecutionNode(
            user_id=owner.id,
            tenant_id=owner.tenant_id,
            name=f"device-{owner.id}",
            platform="linux",
            app_version="0.2.0",
            status=ExecutionNodeStatus.online,
            public_key="private-node-key",
        )
        connection = ToolConnection(
            user_id=owner.id,
            kind=ToolConnectionKind.api_key,
            provider="synthetic",
            display_name=f"connection-{owner.id}",
            secret_ref="private-secret-reference",
            scopes=["read"],
            metadata_json={"content": "private-connection-data"},
        )
        db.add_all([node, connection])
        await db.flush()
        db.add(
            ToolExecution(
                user_id=owner.id,
                tenant_id=owner.tenant_id,
                connection_id=connection.id,
                node_id=node.id,
                tool_name="read_file",
                tool_version="1",
                execution_location="desktop",
                risk_level="read",
                arguments_hash="b" * 64,
                status=ToolExecutionStatus.succeeded,
                started_at=datetime.now(UTC),
            )
        )
        db.add(
            ResourceGrant(
                user_id=owner.id,
                node_id=node.id,
                kind=ResourceGrantKind.directory,
                resource_id="private-local-path-reference",
                display_name=f"grant-{owner.id}",
                scopes=["read", "write"],
            )
        )
    await db.commit()
    response = await client.get("/api/v1/me/permissions", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 3
    assert {item["kind"] for item in data["items"]} == {"tool", "connection", "device"}
    assert all(str(test_user.id) in item["name"] for item in data["items"])
    assert all(
        item["lastUsedAt"] is not None
        for item in data["items"]
        if item["kind"] in {"connection", "device"}
    )
    for private in (
        str(operator_user.id),
        "private-node-key",
        "private-secret-reference",
        "private-connection-data",
        "private-local-path-reference",
    ):
        assert private not in response.text
    filtered = await client.get(
        "/api/v1/me/permissions",
        params={"kind": "connection", "limit": 1},
        headers=auth_headers,
    )
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["kind"] == "connection"
    next_page = await client.get(
        "/api/v1/me/permissions", params={"limit": 1, "offset": 3}, headers=auth_headers
    )
    assert next_page.json()["items"] == []


async def test_memory_expiry_and_automation_usage_are_real(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    auth_headers: dict[str, str],
) -> None:
    """记忆有效期真实过滤，自动化最近触发有来源，正文不进入权限页。"""
    now = datetime.now(UTC)
    for expiry in (now - timedelta(days=1), now + timedelta(days=1)):
        db.add(
            Memory(
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                memory_type=MemoryType.preference,
                content="private-memory-content",
                source_type="manual",
                status=MemoryStatus.active,
                valid_until=expiry,
                last_used_at=now,
            )
        )
    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="合成助理",
        default_model="synthetic",
    )
    db.add(assistant)
    await db.flush()
    automation = Automation(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        assistant_id=assistant.id,
        name="合成自动化",
        goal="private-automation-goal",
        timezone="UTC",
    )
    db.add(automation)
    await db.flush()
    db.add(
        AutomationRun(
            automation_id=automation.id,
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            occurrence_key="permissions-check",
            scheduled_for=now,
            created_at=now,
        )
    )
    await db.commit()
    response = await client.get("/api/v1/me/permissions", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["counts"]["memory"] == 1
    assert data["counts"]["automation"] == 1
    assert all(item["lastUsedAt"] is not None for item in data["items"])
    assert "private-memory-content" not in response.text
    assert "private-automation-goal" not in response.text


async def test_personal_pause_only_changes_current_user_and_is_audited(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    auth_headers: dict[str, str],
) -> None:
    """个人暂停不改变其他账户或平台开关，布尔入参必须合法。"""
    for paused in (True, False):
        response = await client.post(
            "/api/v1/me/agent-pause", json={"paused": paused}, headers=auth_headers
        )
        assert response.status_code == 200
        assert response.json()["agentPaused"] is paused
        await db.refresh(test_user)
        await db.refresh(operator_user)
        assert test_user.agent_paused is paused
        assert operator_user.agent_paused is False
    invalid = await client.post(
        "/api/v1/me/agent-pause", json={"paused": "yes"}, headers=auth_headers
    )
    assert invalid.status_code == 422
    events = (await db.scalars(select(AuditEvent).where(AuditEvent.action == "agent.pause"))).all()
    assert len(events) == 2
    assert all(event.actor_user_id == test_user.id for event in events)


async def test_bulk_revocation_invalidates_node_jobs_and_preserves_other_owner(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    auth_headers: dict[str, str],
) -> None:
    """设备撤销更新令牌版本和排队任务；批量连接撤销不会误伤他人。"""
    nodes: list[ExecutionNode] = []
    connections: list[ToolConnection] = []
    jobs: list[ToolExecution] = []
    for owner in (test_user, operator_user):
        node = ExecutionNode(
            user_id=owner.id,
            tenant_id=owner.tenant_id,
            name="合成节点",
            platform="linux",
            app_version="0.2.0",
            status=ExecutionNodeStatus.online,
            token_version=3,
            public_key=base64.b64encode(
                Ed25519PrivateKey.generate()
                .public_key()
                .public_bytes(Encoding.Raw, PublicFormat.Raw)
            ).decode("ascii"),
            pairing_code_hash=f"pairing-{owner.id}",
            pairing_expires_at=datetime.now(UTC),
        )
        connection = ToolConnection(
            user_id=owner.id,
            kind=ToolConnectionKind.api_key,
            provider="synthetic",
            display_name="合成连接",
        )
        db.add_all([node, connection])
        await db.flush()
        job = ToolExecution(
            user_id=owner.id,
            tenant_id=owner.tenant_id,
            node_id=node.id,
            tool_name="read_file",
            tool_version="1",
            execution_location="desktop",
            risk_level="read",
            arguments_hash="a" * 64,
            status=ToolExecutionStatus.queued,
        )
        db.add(job)
        nodes.append(node)
        connections.append(connection)
        jobs.append(job)
    await db.commit()
    node_token = create_node_token(nodes[0], expires_at=datetime.now(UTC) + timedelta(minutes=5))
    runtime = ToolRuntimeService()
    assert (await runtime.authenticate_node(node_token, db=db)).id == nodes[0].id
    for kind in ("connections", "devices"):
        response = await client.post(f"/api/v1/me/revoke-all/{kind}", headers=auth_headers)
        assert response.status_code == 200
        assert response.json()["revoked"] == 1
    for model in [*nodes, *connections, *jobs]:
        await db.refresh(model)
    assert connections[0].status == ToolConnectionStatus.revoked
    assert connections[1].status == ToolConnectionStatus.active
    assert nodes[0].status == ExecutionNodeStatus.revoked
    assert nodes[0].token_version == 4
    assert nodes[0].pairing_code_hash is None
    assert nodes[0].pairing_expires_at is None
    assert jobs[0].status == ToolExecutionStatus.cancelled
    assert nodes[1].status == ExecutionNodeStatus.online
    assert nodes[1].token_version == 3
    assert jobs[1].status == ToolExecutionStatus.queued
    with pytest.raises(ToolRuntimeError, match="EXECUTION_NODE_REVOKED"):
        await runtime.authenticate_node(node_token, db=db)
    invalid = await client.post("/api/v1/me/revoke-all/unknown", headers=auth_headers)
    assert invalid.status_code == 422


async def test_bulk_connections_also_stops_independent_mcp_servers(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    auth_headers: dict[str, str],
) -> None:
    """未绑定凭据连接的 MCP 也属于连接总览和紧急撤销范围。"""
    servers: list[McpServer] = []
    for owner in (test_user, operator_user):
        server = McpServer(
            user_id=owner.id,
            name="合成连接器",
            endpoint_url="https://private-endpoint.invalid",
            status=McpServerStatus.active,
            enabled_tools=["echo"],
        )
        servers.append(server)
        db.add(server)
    await db.commit()
    response = await client.get("/api/v1/me/permissions", headers=auth_headers)
    assert response.json()["counts"]["connection"] == 1
    assert response.json()["items"][0]["id"] == str(servers[0].id)
    assert "private-endpoint" not in response.text
    response = await client.post("/api/v1/me/revoke-all/connections", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["revoked"] == 1
    for server in servers:
        await db.refresh(server)
    assert servers[0].status == McpServerStatus.paused
    assert servers[1].status == McpServerStatus.active
    response = await client.get("/api/v1/me/permissions", headers=auth_headers)
    assert response.json()["total"] == 0
