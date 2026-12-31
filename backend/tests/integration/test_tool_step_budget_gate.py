"""每个工具Step前的预算与活动时限，以及无扣减的恢复准入。"""

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.budget import UserBudget
from app.models.model_config import ModelConfig
from app.models.policy import PolicyScope, PolicyVersion
from app.models.safety_event import SafetyEvent
from app.models.tool_runtime import ToolExecution, ToolExecutionStatus
from app.models.user import User
from app.services.agent.coordinator import AgentCoordinator, CoordinatorBudget
from app.services.agent.errors import AgentErrorCode
from app.services.ai_service import (
    ModelCompleted,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallStart,
    UsageDelta,
)
from app.tools.contracts import ToolRisk, ToolSpec
from app.tools.registry import ToolRegistry
from tests.conftest import TestSessionLocal
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_kill_switch import _persisted_run
from tests.unit.test_execution_node_protocol import _registered_node


def _events(names: list[str]) -> list[object]:
    events: list[object] = []
    for i, name in enumerate(names):
        events += [
            ToolCallStart(tool_call_id=str(i), name=name),
            ToolCallArgumentsDelta(
                tool_call_id=str(i),
                args_chunk=json.dumps(
                    {"url": "https://example.com"} if name == "browser_open_url" else {}
                ),
            ),
            ToolCallEnd(tool_call_id=str(i)),
        ]
    return [
        *events,
        UsageDelta(input_tokens=100, output_tokens=10, total_tokens=110),
        ModelCompleted(finish_reason="tool_calls"),
    ]


async def test_each_tool_rechecks_budget_after_independent_update(
    db: AsyncSession, test_user: User
) -> None:
    """模型结束后另一会话收紧预算，第二工具不能被创建或执行。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    db.add(UserBudget(user_id=str(test_user.id), daily_cost_cny_limit=Decimal("10")))
    await db.commit()
    calls: list[str] = []
    registry = ToolRegistry()

    async def first(*_args):
        calls.append("first")
        async with TestSessionLocal() as other:
            budget = await other.get(UserBudget, str(test_user.id))
            budget.daily_cost_cny_limit = Decimal("0")
            await other.commit()
        return {}

    def second(*_args):
        calls.append("second")
        return {}

    for name, handler in (("first", first), ("second", second)):
        registry.register(
            ToolSpec(
                name=name,
                description="合成工具",
                input_schema={"type": "object"},
                risk_level=ToolRisk.read,
                data_region="local",
                execution_location="cloud",
            ),
            handler,
        )

    async def stream(*_args, **_kwargs):
        for event in _events(["first", "second"]):
            yield event

    result = await AgentCoordinator(
        model_stream=stream,
        tool_registry=registry,
        budget=CoordinatorBudget(max_tokens=200000, max_cost_cny=Decimal("1")),
    ).run(run, db=db)
    assert result.status is AgentRunStatus.waiting_budget
    assert calls == ["first"]
    assert (
        await db.scalar(
            select(func.count(ToolExecution.id)).where(
                ToolExecution.run_id == run.id, ToolExecution.tool_name == "second"
            )
        )
        == 0
    )


async def test_next_desktop_tool_cannot_dispatch_after_time_exhausted(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """前一工具耗尽活动时长后，下一桌面任务不能留下queued投递窗口。"""
    from app.services.agent import coordinator as module
    from app.services.tool_runtime_service import ToolRuntimeService

    clock = [0.0]
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    registry = ToolRegistry()

    def first(*_args):
        clock[0] = 2.0
        return {}

    registry.register(
        ToolSpec(
            name="first",
            description="合成工具",
            input_schema={"type": "object"},
            risk_level=ToolRisk.read,
            data_region="local",
            execution_location="cloud",
        ),
        first,
    )
    registry.register(ToolRuntimeService().registry.get_spec("browser_open_url"), lambda *_args: {})
    service = ToolRuntimeService(registry)
    node, _, _ = await _registered_node(service, db, test_user, capabilities=["browser_open_url"])
    from datetime import UTC, datetime

    from app.models.tool_runtime import ExecutionNodeStatus

    node.status = ExecutionNodeStatus.online
    node.last_seen_at = datetime.now(UTC)
    await db.commit()
    dispatched: list[str] = []

    async def stream(*_args, **_kwargs):
        for event in _events(["first", "browser_open_url"]):
            yield event

    coordinator = AgentCoordinator(
        model_stream=stream,
        tool_registry=registry,
        budget=CoordinatorBudget(
            max_tokens=200000, max_cost_cny=Decimal("1"), max_duration_seconds=1
        ),
    )

    async def dispatch(execution, *, timeout_seconds, db):
        dispatched.append(str(execution.id))
        await db.commit()
        return {}

    monkeypatch.setattr(coordinator, "_await_desktop_execution", dispatch)
    result = await coordinator.run(run, db=db)
    assert result.status is AgentRunStatus.waiting_budget
    assert dispatched == []
    assert (
        await db.scalar(
            select(func.count(ToolExecution.id)).where(
                ToolExecution.run_id == run.id, ToolExecution.tool_name == "browser_open_url"
            )
        )
        == 0
    )


@pytest.mark.parametrize("blocked_by", ["model_daily", "concurrency"])
async def test_recovery_does_not_requeue_known_admission_blocks(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch, blocked_by: str
) -> None:
    """恢复器必须使用与模型预留相同的日额/并发准入，不制造等待抖动。"""
    from app.workers import recovery_worker as module

    run = await _persisted_run(db, test_user)
    run.status = AgentRunStatus.waiting_budget
    run.model_prices = {"input": 1.0, "output": 1.0}
    model = await db.get(ModelConfig, run.model)
    assert model is not None
    model.daily_token_limit = 100 if blocked_by == "model_daily" else None
    running = None
    if blocked_by == "concurrency":
        policy = PolicyVersion(
            scope=PolicyScope.platform.value, version=1, rules={"limits": {"max_concurrency": 1}}
        )
        db.add(policy)
        await db.flush()
        run.policy_version_ids = {"platform": policy.id}
        running = AgentRun(
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            assistant_id=run.assistant_id,
            goal="占用名额",
            model=run.model,
            status=AgentRunStatus.running,
        )
        db.add(running)
    await db.commit()
    enqueued = []

    class Queue:
        async def enqueue(self, *args, **_kwargs):
            enqueued.append(args)
            return True

    monkeypatch.setattr(module, "AsyncSessionLocal", TestSessionLocal)
    monkeypatch.setattr(module, "AgentQueue", lambda *_args: Queue())
    assert await module._release_waiting_budget(test_user.id, run.id) is False
    assert await module._release_waiting_budget(test_user.id, run.id) is False
    assert enqueued == []
    assert await db.scalar(select(func.count(SafetyEvent.id))) == 0
    model.daily_token_limit = 200000
    if running is not None:
        running.status = AgentRunStatus.succeeded
    await db.commit()
    assert await module._release_waiting_budget(test_user.id, run.id) is True
    assert len(enqueued) == 1


@pytest.mark.parametrize("remaining", [0.0, -0.1])
async def test_desktop_deadline_never_commits_queued_execution(
    db: AsyncSession, test_user: User, remaining: float
) -> None:
    """投递最后一刻时限耗尽时，其他会话始终看不到可领取任务。"""
    from app.services.tool_runtime_service import ToolRuntimeService

    run = await _persisted_run(db, test_user)
    service = ToolRuntimeService()
    node, _, _ = await _registered_node(service, db, test_user, capabilities=["read_clipboard"])
    await db.commit()
    execution = await service.create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="read_clipboard",
        arguments={},
        execution_location="desktop",
        node_id=node.id,
        run_id=run.id,
        db=db,
    )
    result = await AgentCoordinator(tool_registry=service.registry)._await_desktop_execution(
        execution, timeout_seconds=remaining, db=db
    )
    assert result.status is AgentRunStatus.waiting_budget
    assert result.error_code is AgentErrorCode.AGENT_TIME_BUDGET_EXCEEDED
    async with TestSessionLocal() as other:
        assert await other.get(ToolExecution, execution.id) is None
        assert (
            await other.scalar(
                select(func.count(SafetyEvent.id)).where(
                    SafetyEvent.kind == "budget_exceeded",
                    SafetyEvent.subject_id == "read_clipboard",
                )
            )
            == 1
        )
    await db.commit()
    assert execution.status is ToolExecutionStatus.failed
