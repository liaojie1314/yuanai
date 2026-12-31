"""后台页面消费的真实元数据、审计过滤与诊断审批列表。"""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentModelCall
from app.models.assistant import Assistant
from app.models.automation import Automation, AutomationRun
from app.models.break_glass import BreakGlassRequest, BreakGlassStatus
from app.models.tool_runtime import (
    ExecutionNode,
    ExecutionNodeStatus,
    ToolExecution,
    ToolExecutionStatus,
)
from app.models.user import User
from app.services.governance import audit_service


async def test_node_metadata_has_real_job_and_recorded_protocol(
    client: AsyncClient, db: AsyncSession, test_user: User, operator_auth_headers: dict[str, str]
) -> None:
    """仅返回正式登记的版本与本节点运行任务摘要，正文和密钥不能进入响应。"""
    node = ExecutionNode(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="合成设备",
        platform="linux",
        app_version="0.2.0",
        status=ExecutionNodeStatus.online,
        policy={"negotiated_protocol_version": "1", "private": "hidden-node-detail"},
    )
    db.add(node)
    await db.flush()
    job = ToolExecution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        node_id=node.id,
        tool_name="read_file",
        tool_version="1",
        execution_location="desktop",
        risk_level="read",
        arguments_hash="a" * 64,
        arguments_preview={"secret": "private-content"},
        status=ToolExecutionStatus.running,
    )
    db.add(job)
    await db.commit()
    response = await client.get("/api/v1/admin/nodes", headers=operator_auth_headers)
    assert response.status_code == 200
    row = response.json()["nodes"][0]
    assert row["appVersion"] == "0.2.0"
    assert row["protocolVersion"] == "1"
    assert row["currentJobs"][0] == {
        "id": str(job.id),
        "toolName": "read_file",
        "status": "running",
    }
    assert "private-content" not in response.text
    assert "hidden-node-detail" not in response.text


async def test_automation_recent_trigger_and_settled_cost(
    client: AsyncClient, db: AsyncSession, test_user: User, operator_auth_headers: dict[str, str]
) -> None:
    """消费账本独立聚合，不因运行与模型调用的乘积重复计数。"""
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
        name="合成任务",
        goal="hidden-goal",
        timezone="UTC",
    )
    db.add(automation)
    await db.flush()
    now = datetime.now(UTC)
    for index in range(2):
        db.add(
            AutomationRun(
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                automation_id=automation.id,
                occurrence_key=str(index),
                scheduled_for=now,
                created_at=now,
            )
        )
    for settled in (True, True, False):
        db.add(
            AgentModelCall(
                run_id=uuid.uuid4(),
                user_id=test_user.id,
                model_key="synthetic",
                automation_id=automation.id,
                tokens=5,
                cost_cny=Decimal("1.25"),
                settled=settled,
            )
        )
    await db.commit()
    response = await client.get("/api/v1/admin/automations", headers=operator_auth_headers)
    assert response.status_code == 200
    row = response.json()["automations"][0]
    assert row["runs"] == 2
    assert row["costCny"] == 2.5
    assert row["lastTriggeredAt"] is not None
    assert "hidden-goal" not in response.text


async def test_audit_actor_and_time_filters(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    operator_auth_headers: dict[str, str],
) -> None:
    """筛选参数真实进入服务查询且保留全链校验。"""
    await audit_service.record(
        db, action="test.one", actor=test_user, resource_type="synthetic", outcome="success"
    )
    await audit_service.record(
        db, action="test.two", actor=operator_user, resource_type="synthetic", outcome="success"
    )
    await db.commit()
    response = await client.get(
        "/api/v1/admin/audit-log",
        params={"actor_user_id": str(test_user.id)},
        headers=operator_auth_headers,
    )
    assert [row["action"] for row in response.json()["events"]] == ["test.one"]
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    response = await client.get(
        "/api/v1/admin/audit-log", params={"since": future}, headers=operator_auth_headers
    )
    assert response.json()["events"] == []


async def test_break_glass_listing_scopes_requester_and_reviewer(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    admin_user: User,
    operator_auth_headers: dict[str, str],
    security_admin_auth_headers: dict[str, str],
) -> None:
    """operator 只能看自己的紧急请求，批准人可查看队列，用户主动授权不混入。"""
    for actor, ticket in ((operator_user, "OWN"), (admin_user, "OTHER")):
        db.add(
            BreakGlassRequest(
                target_user_id=test_user.id,
                requested_by=actor.id,
                ticket=ticket,
                reason="合成故障排查",
                fields=["arguments"],
                duration_minutes=5,
                status=BreakGlassStatus.pending,
            )
        )
    await db.commit()
    response = await client.get("/api/v1/admin/break-glass", headers=operator_auth_headers)
    assert response.status_code == 200
    assert [row["ticket"] for row in response.json()["requests"]] == ["OWN"]
    response = await client.get(
        "/api/v1/admin/break-glass",
        params={"status": "pending", "limit": 1, "offset": 1},
        headers=security_admin_auth_headers,
    )
    assert response.status_code == 200
    assert response.json()["total"] == 2
    assert len(response.json()["requests"]) == 1
