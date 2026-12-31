"""实际运行产生的失败工具步骤可经后台安全重试。"""

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun, AgentRunStatus, AgentStep, AgentStepKind
from app.models.tool_runtime import ToolExecution, ToolExecutionStatus
from app.models.user import User
from app.services.agent.coordinator import AgentCoordinator, CoordinatorBudget
from app.services.ai_service import (
    ModelCompleted,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallStart,
    UsageDelta,
)
from app.services.tool_runtime_service import ToolRuntimeService
from app.tools.contracts import ToolError, ToolErrorCode
from app.tools.registry import ToolRegistry
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_kill_switch import _persisted_run


async def test_coordinator_failed_tool_can_be_retried_from_diagnostics(
    db: AsyncSession,
    client: AsyncClient,
    test_user: User,
    admin_auth_headers: dict[str, str],
) -> None:
    """从模型工具事件写入真实失败记录，再只重试该只读工具并保留原失败。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    registry = ToolRegistry()

    def fail(*_args: object) -> dict[str, object]:
        raise ToolError(ToolErrorCode.TIMEOUT, "合成瞬时故障")

    registry.register(ToolRuntimeService().registry.get_spec("calculate"), fail)

    async def stream(
        *_args: object, **_kwargs: object
    ) -> AsyncIterator[
        ToolCallStart | ToolCallArgumentsDelta | ToolCallEnd | UsageDelta | ModelCompleted
    ]:
        yield ToolCallStart(tool_call_id="calculate-1", name="calculate")
        yield ToolCallArgumentsDelta(
            tool_call_id="calculate-1", args_chunk='{"expression":"1 + 2 * 3"}'
        )
        yield ToolCallEnd(tool_call_id="calculate-1")
        yield UsageDelta(input_tokens=100, output_tokens=10, total_tokens=110)
        yield ModelCompleted(finish_reason="tool_calls")

    result = await AgentCoordinator(
        model_stream=stream,
        tool_registry=registry,
        budget=CoordinatorBudget(max_tokens=200000, max_cost_cny=Decimal("1")),
    ).run(run, db=db)
    await db.commit()
    assert result.status is AgentRunStatus.failed
    step = await db.scalar(
        select(AgentStep).where(AgentStep.run_id == run.id, AgentStep.kind == AgentStepKind.tool)
    )
    assert step is not None
    retry_path = f"/api/v1/admin/agent-runs/{run.id}/steps/{step.sequence}/retry"
    response = await client.post(
        retry_path,
        headers=admin_auth_headers,
    )
    assert response.status_code == 202, response.text
    replacement_id = uuid.UUID(response.json()["runId"])
    assert replacement_id != run.id
    replacement = await db.get(AgentRun, replacement_id)
    assert replacement is not None and replacement.status is AgentRunStatus.succeeded
    assert replacement.parent_run_id == run.id
    retried = await db.scalar(select(ToolExecution).where(ToolExecution.run_id == replacement_id))
    assert retried is not None and retried.status is ToolExecutionStatus.succeeded
    assert retried.result_json is not None and retried.result_json["data"]["result"] == 7
    assert list(
        await db.scalars(select(AgentStep.kind).where(AgentStep.run_id == replacement_id))
    ) == [AgentStepKind.tool]
    await db.refresh(run)
    assert run.status is AgentRunStatus.failed
    again = await client.post(
        retry_path,
        headers=admin_auth_headers,
    )
    assert again.status_code == 202 and again.json()["runId"] == str(replacement_id)
