"""节点投递和 MCP 审批恢复的治理消费回归。"""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.approval import ApprovalRequest, ApprovalStatus
from app.models.policy import PolicyScope, PolicyVersion
from app.models.tool_runtime import McpServer, McpServerStatus, ToolExecutionStatus
from app.models.user import User
from app.services.governance import flag_service
from app.services.tool_runtime_service import ToolRuntimeError, ToolRuntimeService
from tests.governance_fixtures import synthetic_mcp_region, synthetic_node_region  # noqa: F401
from tests.integration.test_mcp_runtime import _mcp_response
from tests.unit.test_execution_node_protocol import _registered_node


async def test_mcp_resume_uses_saved_policy_before_consuming_approval(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """审批恢复从开始就消费原版本，不被排队期间的新版本替换。"""
    calls: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        calls.append("call")
        payload = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": payload["id"],
                "result": {"content": [{"type": "text", "text": "ok"}]},
            },
        )

    monkeypatch.setattr(
        "app.services.tool_runtime_service.validate_public_url", lambda value: value
    )
    service = ToolRuntimeService(mcp_transport=httpx.MockTransport(handle))
    server = McpServer(
        user_id=test_user.id,
        name="合成 MCP",
        endpoint_url="https://example.com/mcp",
        status=McpServerStatus.active,
        schema_snapshot=_mcp_response()["result"],
        enabled_tools=["publish"],
    )
    old = PolicyVersion(scope=PolicyScope.platform.value, version=1, rules={"denied_tools": []})
    db.add_all([server, old])
    await db.commit()
    execution = await service.create_mcp_execution(
        server.id,
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="publish",
        arguments={"message": "synthetic"},
        db=db,
    )
    approval = await db.scalar(
        select(ApprovalRequest).where(ApprovalRequest.tool_execution_id == execution.id)
    )
    assert approval is not None
    approval.status = ApprovalStatus.approved
    approval.decided_at = datetime.now(UTC)
    db.add(
        PolicyVersion(
            scope=PolicyScope.platform.value, version=2, rules={"denied_tools": ["publish"]}
        )
    )
    await db.commit()
    result = await service.create_mcp_execution(
        server.id,
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="publish",
        arguments={"message": "synthetic"},
        approval_id=approval.id,
        db=db,
    )
    assert result.status is ToolExecutionStatus.succeeded
    assert result.policy_version_ids == {"platform": old.id}
    assert calls == ["call"]


@pytest.mark.parametrize("target", ["node", "tool", "user"])
async def test_node_offer_and_reoffer_observe_kill_switch(
    db: AsyncSession, test_user: User, target: str
) -> None:
    """已登记且已投递但未接受的任务，重投前必须消费动态开关。"""
    service = ToolRuntimeService()
    node, _, _ = await _registered_node(service, db, test_user, capabilities=["browser_open_url"])
    execution = await service.create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="browser_open_url",
        arguments={"url": "https://example.com"},
        execution_location="desktop",
        node_id=node.id,
        db=db,
    )
    await db.commit()
    offers = await service.list_node_messages(node, db=db)
    assert len(offers) == 1 and offers[0][1]["type"] == "job_offer"
    execution.node_last_delivered_at = datetime.now(UTC) - timedelta(hours=1)
    await db.commit()
    key = (
        f"node.{node.id}.disabled"
        if target == "node"
        else "tool.browser_open_url.disabled"
        if target == "tool"
        else f"users.{test_user.id}.agent_paused"
    )
    await flag_service.upsert_flag(db, key, enabled=True)
    await db.commit()
    assert await service.list_node_messages(node, db=db) == []
    assert execution.status is ToolExecutionStatus.failed
    assert execution.error_code in {"NODE_KILLED", "TOOL_KILLED", "AGENT_PAUSED"}


async def test_node_acceptance_after_kill_is_rejected(db: AsyncSession, test_user: User) -> None:
    """节点在熔断后才接受旧offer，服务器不能确认开始执行。"""
    service = ToolRuntimeService()
    node, _, _ = await _registered_node(service, db, test_user, capabilities=["browser_open_url"])
    execution = await service.create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="browser_open_url",
        arguments={"url": "https://example.com"},
        execution_location="desktop",
        node_id=node.id,
        db=db,
    )
    await db.commit()
    await flag_service.upsert_flag(db, f"node.{node.id}.disabled", enabled=True)
    await db.commit()
    with pytest.raises(ToolRuntimeError, match="NODE_KILLED"):
        await service.apply_node_message(
            node, {"type": "accepted", "execution_id": str(execution.id)}, db=db
        )
    assert execution.status is ToolExecutionStatus.queued
