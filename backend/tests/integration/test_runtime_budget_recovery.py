"""跨 Worker 的同 Run 预留与治理等待后的限额恢复。"""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun, AgentRunStatus, AgentStep, AgentStepKind, AgentStepStatus
from app.models.user import User
from app.services.agent.coordinator import AgentCoordinator, CoordinatorBudget
from app.services.ai_service import ModelCompleted, UsageDelta
from app.services.governance import budget_service, policy_service
from tests.conftest import TestSessionLocal
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_kill_switch import _persisted_run, _web_search_registry


async def test_same_run_loaded_by_two_workers_reserves_only_once(
    db: AsyncSession, test_user: User
) -> None:
    """两会话先读同一旧快照，咨询锁后仍只能创建一份未结算预留。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    await db.commit()
    ready = asyncio.Event()
    loaded = 0

    async def reserve() -> int:
        nonlocal loaded
        async with TestSessionLocal() as session:
            stale = await session.get(AgentRun, run.id)
            owner = await session.get(User, test_user.id)
            assert stale is not None and owner is not None
            loaded += 1
            if loaded == 2:
                ready.set()
            await ready.wait()
            return await budget_service.reserve_model_call(
                session,
                owner,
                stale,
                input_bound=100,
                policy=None,
                max_tokens=200000,
                max_cost_cny=Decimal("1"),
            )

    results = await asyncio.gather(reserve(), reserve(), return_exceptions=True)
    assert sum(isinstance(result, int) for result in results) == 1
    assert sum(isinstance(result, budget_service.BudgetExceededError) for result in results) == 1


async def test_concurrency_limit_counts_run_between_model_and_tool(
    db: AsyncSession, test_user: User
) -> None:
    """模型已结算但仍执行工具的 Run 继续占用并发名额。"""
    running = await _persisted_run(db, test_user)
    running.status = AgentRunStatus.running
    other = AgentRun(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        assistant_id=running.assistant_id,
        goal="并发",
        model="runtime-test-model",
    )
    db.add(other)
    other.model_prices = {"input": 1.0, "output": 1.0}
    await db.commit()
    with pytest.raises(budget_service.BudgetExceededError, match="concurrency"):
        await budget_service.reserve_model_call(
            db,
            test_user,
            other,
            input_bound=100,
            policy=policy_service.EffectivePolicy({"limits": {"max_concurrency": 1}}),
            max_tokens=200000,
            max_cost_cny=Decimal("1"),
        )


async def test_budget_wait_does_not_consume_execution_duration(
    db: AsyncSession, test_user: User
) -> None:
    """跨日等待预算不算执行用时，恢复后仍累计已完成 Step 的活动时间。"""
    run = await _persisted_run(db, test_user)
    start = datetime.now(UTC) - timedelta(days=1)
    run.started_at = start
    run.status = AgentRunStatus.waiting_budget
    run.model_prices = {"input": 1.0, "output": 1.0}
    run.current_step = 1
    run.steps.append(
        AgentStep(
            run_id=run.id,
            sequence=1,
            kind=AgentStepKind.model,
            status=AgentStepStatus.succeeded,
            started_at=start,
            finished_at=start + timedelta(seconds=1),
        )
    )
    await db.commit()
    calls = 0

    async def stream(*args: object, **kwargs: object):
        nonlocal calls
        calls += 1
        yield UsageDelta(input_tokens=100, output_tokens=10, total_tokens=110)
        yield ModelCompleted()

    result = await AgentCoordinator(
        model_stream=stream,
        tool_registry=_web_search_registry(),
        budget=CoordinatorBudget(
            max_tokens=200000, max_cost_cny=Decimal("1"), max_duration_seconds=10
        ),
    ).run(run, db=db)
    assert result.status is AgentRunStatus.succeeded
    assert calls == 1


async def test_fractional_cost_rounding_cannot_reopen_run_budget(
    db: AsyncSession, test_user: User
) -> None:
    """Run 汇总列的显示精度不得覆盖逐调用账本里的真实消费。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 0.4, "output": 0.0}
    await db.commit()
    await budget_service.reserve_model_call(
        db,
        test_user,
        run,
        input_bound=1,
        policy=None,
        max_tokens=200000,
        max_cost_cny=Decimal("0.0000006"),
    )
    await budget_service.settle_model_call(db, test_user, run, input_tokens=1, output_tokens=0)
    await db.refresh(run)
    assert run.estimated_cost_cny == 0
    with pytest.raises(budget_service.BudgetExceededError, match="model_call"):
        await budget_service.reserve_model_call(
            db,
            test_user,
            run,
            input_bound=1,
            policy=None,
            max_tokens=200000,
            max_cost_cny=Decimal("0.0000006"),
        )
