"""预算硬上限的落库行为与恢复路径。"""

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.assistant import Assistant
from app.models.budget import UserBudget
from app.models.safety_event import SafetyEvent
from app.models.user import User
from app.services.governance import budget_service
from app.services.governance.budget_service import BudgetExceededError
from tests.conftest import TestSessionLocal
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401


async def _run_row(
    db: AsyncSession, user: User, cost_cny: Decimal = Decimal("0"), status=AgentRunStatus.succeeded
) -> AgentRun:
    assistant = Assistant(
        user_id=user.id,
        tenant_id=user.tenant_id,
        name="预算测试",
        default_model="runtime-test-model",
    )
    db.add(assistant)
    await db.flush()
    run = AgentRun(
        user_id=user.id,
        tenant_id=user.tenant_id,
        assistant_id=assistant.id,
        goal="预算测试",
        model="runtime-test-large-model",
        status=status,
        estimated_cost_cny=cost_cny,
    )
    db.add(run)
    await db.commit()
    return run


async def test_hard_cap_blocks_and_records_safety_event(db: AsyncSession, test_user: User) -> None:
    await _run_row(db, test_user, cost_cny=Decimal("5.0"))
    db.add(UserBudget(user_id=str(test_user.id), daily_cost_cny_limit=Decimal("5.0")))
    await db.commit()

    with pytest.raises(BudgetExceededError) as info:
        await budget_service.check_budget_gate(db, test_user)
    assert info.value.scope == "daily_cost"
    await db.commit()

    events = (
        (await db.execute(select(SafetyEvent).where(SafetyEvent.kind == "budget_exceeded")))
        .scalars()
        .all()
    )
    assert events and events[-1].user_id == test_user.id


async def test_soft_warn_records_event_without_blocking(db: AsyncSession, test_user: User) -> None:
    await _run_row(db, test_user, cost_cny=Decimal("8.0"))
    db.add(UserBudget(user_id=str(test_user.id), daily_cost_cny_limit=Decimal("10.0")))
    await db.commit()

    await budget_service.check_budget_gate(db, test_user)  # 不抛
    await db.commit()
    events = (
        (await db.execute(select(SafetyEvent).where(SafetyEvent.kind == "budget_soft_warning")))
        .scalars()
        .all()
    )
    assert events


async def test_monthly_token_limit_blocks(db: AsyncSession, test_user: User) -> None:
    run = await _run_row(db, test_user)
    run.input_tokens = 900
    run.output_tokens = 100
    db.add(UserBudget(user_id=str(test_user.id), monthly_token_limit=1000))
    await db.commit()

    with pytest.raises(BudgetExceededError) as info:
        await budget_service.check_budget_gate(db, test_user)
    assert info.value.scope == "monthly_tokens"


async def test_concurrent_gate_serializes_per_user(db: AsyncSession, test_user: User) -> None:
    """用户级咨询锁串行化：A 持锁未提交时 B 的闸必须等待。"""

    db.add(UserBudget(user_id=str(test_user.id), daily_cost_cny_limit=Decimal("10")))
    await db.commit()

    async with TestSessionLocal() as session_a:
        await budget_service.check_budget_gate(session_a, test_user)  # 拿锁，不提交
        task_b = asyncio.create_task(_gate_in_own_session(test_user))
        await asyncio.sleep(0.3)
        assert not task_b.done(), "B 未等 A 释放锁就完成了，串行化失效"
        await session_a.commit()  # 释放锁
        await asyncio.wait_for(task_b, timeout=3)


async def _gate_in_own_session(user: User) -> None:
    async with TestSessionLocal() as session:
        await budget_service.check_budget_gate(session, user)


async def test_effective_budgets_takes_minimum(db: AsyncSession, test_user: User) -> None:
    from app.core.config import settings
    from app.models.automation import Automation

    db.add(
        UserBudget(
            user_id=str(test_user.id),
            monthly_token_limit=50_000,
            monthly_cost_cny_limit=Decimal("8"),
        )
    )
    await db.flush()
    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="自动化所属助理",
        default_model="runtime-test-model",
    )
    db.add(assistant)
    await db.flush()
    automation = Automation(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        assistant_id=assistant.id,
        name="限预算自动化",
        goal="预算测试",
        timezone="UTC",
        budget_per_run_cny=Decimal("2"),
    )
    db.add(automation)
    await db.commit()

    tokens, cost, duration = await budget_service.effective_budgets(db, test_user, automation)
    assert tokens == 50_000
    assert cost == Decimal("2")  # 自动化单次限收紧到 2
    assert duration == float(settings.agent_default_max_duration_seconds)

    tokens_none, cost_none, _ = await budget_service.effective_budgets(db, test_user)
    assert tokens_none == 50_000
    assert cost_none == Decimal("8")


async def test_waiting_budget_release_after_window_reset(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """waiting_budget 的 Run 在预算恢复后由恢复函数转回 queued。"""

    from app.workers import recovery_worker as module

    run = await _run_row(db, test_user, status=AgentRunStatus.waiting_budget)
    run.model_prices = {"input": 1.0, "output": 2.0}
    run.model = "runtime-test-model"
    db.add(UserBudget(user_id=str(test_user.id), daily_cost_cny_limit=Decimal("100")))
    await db.commit()

    enqueued: list[tuple[uuid.UUID, uuid.UUID]] = []

    class FakeQueue:
        async def enqueue(self, tenant_id: uuid.UUID, run_id: uuid.UUID, **_kwargs: object) -> bool:
            enqueued.append((tenant_id, run_id))
            return True

    monkeypatch.setattr(module, "AsyncSessionLocal", TestSessionLocal)
    monkeypatch.setattr(module, "AgentQueue", lambda client=None: FakeQueue())

    run.model = "runtime-test-large-model"
    await db.commit()
    assert await module._release_waiting_budget(test_user.id, run.id) is False
    assert enqueued == []
    run.model = "runtime-test-model"
    await db.commit()
    assert await module._release_waiting_budget(test_user.id, run.id) is True
    assert enqueued == [(test_user.id, run.id)]
    await db.refresh(run)
    assert run.status is AgentRunStatus.queued

    # 超限时不再放行：窗口内其他已完成 Run 的消耗顶到上限（waiting 自身不计消耗）
    await _run_row(db, test_user, cost_cny=Decimal("100"))
    assert await module._release_waiting_budget(test_user.id, run.id) is False


async def test_waiting_budget_release_clears_previous_budget_error(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """预算恢复转回 queued 时清空旧预算错误，仍超限时保留等待原因。"""

    from app.workers import recovery_worker as module

    run = await _run_row(db, test_user, status=AgentRunStatus.waiting_budget)
    run.model = "runtime-test-model"
    run.model_prices = {"input": 1.0, "output": 2.0}
    run.error_code = "AGENT_COST_BUDGET_EXCEEDED"
    run.error_message = "Agent 预算已耗尽"
    budget = UserBudget(user_id=str(test_user.id), daily_cost_cny_limit=Decimal("0"))
    db.add(budget)
    await db.commit()

    enqueued: list[tuple[uuid.UUID, uuid.UUID]] = []

    class FakeQueue:
        async def enqueue(self, tenant_id: uuid.UUID, run_id: uuid.UUID, **_kwargs: object) -> bool:
            enqueued.append((tenant_id, run_id))
            return True

    monkeypatch.setattr(module, "AsyncSessionLocal", TestSessionLocal)
    monkeypatch.setattr(module, "AgentQueue", lambda client=None: FakeQueue())

    assert await module._release_waiting_budget(test_user.id, run.id) is False
    await db.refresh(run)
    assert run.status is AgentRunStatus.waiting_budget
    assert run.error_code == "AGENT_COST_BUDGET_EXCEEDED"
    assert run.error_message == "Agent 预算已耗尽"
    assert enqueued == []

    budget.daily_cost_cny_limit = Decimal("100")
    await db.commit()
    assert await module._release_waiting_budget(test_user.id, run.id) is True
    await db.refresh(run)
    assert run.status is AgentRunStatus.queued
    assert run.error_code is None
    assert run.error_message is None
    assert enqueued == [(test_user.id, run.id)]


async def test_governance_waiting_input_release_clears_wait_reason(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """暂停解除后 waiting_input 回到 queued 时不残留治理等待原因。"""

    from app.workers import recovery_worker as module

    run = await _run_row(db, test_user, status=AgentRunStatus.waiting_input)
    run.model = "runtime-test-model"
    run.model_prices = {"input": 1.0, "output": 2.0}
    run.error_message = "AGENT_PAUSED"
    db.add(UserBudget(user_id=str(test_user.id), daily_cost_cny_limit=Decimal("100")))
    await db.commit()

    enqueued: list[tuple[uuid.UUID, uuid.UUID]] = []

    class FakeQueue:
        async def enqueue(self, tenant_id: uuid.UUID, run_id: uuid.UUID, **_kwargs: object) -> bool:
            enqueued.append((tenant_id, run_id))
            return True

    monkeypatch.setattr(module, "AsyncSessionLocal", TestSessionLocal)
    monkeypatch.setattr(module, "AgentQueue", lambda client=None: FakeQueue())

    assert await module._release_waiting_budget(test_user.id, run.id) is True
    await db.refresh(run)
    assert run.status is AgentRunStatus.queued
    assert run.error_code is None
    assert run.error_message is None
    assert enqueued == [(test_user.id, run.id)]
