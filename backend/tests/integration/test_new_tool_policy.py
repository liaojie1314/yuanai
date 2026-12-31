"""全新外部工具动作不能借旧Run选择过期策略。"""

import json

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRunStatus
from app.models.policy import PolicyScope, PolicyVersion
from app.models.tool_runtime import McpServer, McpServerStatus, ToolExecution
from app.models.user import User
from app.services.tool_runtime_service import ToolRuntimeError, ToolRuntimeService
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_kill_switch import _persisted_run, _web_search_registry
from tests.integration.test_mcp_runtime import _mcp_response


@pytest.mark.parametrize("state", [AgentRunStatus.succeeded, AgentRunStatus.waiting_input])
@pytest.mark.parametrize("surface", ["manual", "mcp"])
async def test_new_action_cannot_choose_old_run_policy(
    db: AsyncSession,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
    state: AgentRunStatus,
    surface: str,
) -> None:
    """终态或长期等待的旧Run都不是新动作选择过期策略的凭据。"""
    tool_name = "lookup" if surface == "mcp" else "web_search"
    version = PolicyVersion(scope=PolicyScope.platform.value, version=1, rules={"denied_tools": []})
    db.add(version)
    await db.flush()
    run = await _persisted_run(db, test_user)
    run.status = state
    run.policy_version_ids = {"platform": version.id}
    db.add(
        PolicyVersion(
            scope=PolicyScope.platform.value, version=2, rules={"denied_tools": [tool_name]}
        )
    )
    await db.commit()
    calls: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        calls.append("called")
        payload = json.loads(request.content)
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": payload["id"], "result": {"content": []}}
        )

    service = ToolRuntimeService(_web_search_registry(), mcp_transport=httpx.MockTransport(handle))
    if surface == "mcp":
        monkeypatch.setattr(
            "app.services.tool_runtime_service.validate_public_url", lambda value: value
        )
        server = McpServer(
            user_id=test_user.id,
            name="新动作",
            endpoint_url="https://example.com/mcp",
            status=McpServerStatus.active,
            schema_snapshot=_mcp_response()["result"],
            enabled_tools=["lookup"],
        )
        db.add(server)
        await db.commit()
        with pytest.raises(ToolRuntimeError, match="TOOL_DENIED|TOOL_RUN_NOT_EXECUTABLE"):
            await service.create_mcp_execution(
                server.id,
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                tool_name="lookup",
                arguments={"query": "synthetic"},
                run_id=run.id,
                db=db,
            )
    else:
        with pytest.raises(ToolRuntimeError, match="TOOL_DENIED|TOOL_RUN_NOT_EXECUTABLE"):
            await service.create_manual_execution(
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                tool_name="web_search",
                arguments={"query": "synthetic"},
                execution_location="cloud",
                idempotency_key=None,
                run_id=run.id,
                db=db,
            )
    assert calls == []
    assert (
        await db.scalar(select(func.count(ToolExecution.id)).where(ToolExecution.run_id == run.id))
        == 0
    )
