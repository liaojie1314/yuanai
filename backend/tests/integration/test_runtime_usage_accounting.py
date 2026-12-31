"""供应商用量不完整、特殊计价与预留结算边界。"""

from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRunStatus
from app.models.user import User
from app.services import ai_service
from app.services.agent.coordinator import AgentCoordinator, CoordinatorBudget
from app.services.ai_service import ModelCompleted, UsageDelta
from app.services.governance import budget_service
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_kill_switch import _persisted_run, _web_search_registry


@pytest.mark.parametrize(
    "raw",
    [
        {"total_tokens": 100},
        {"prompt_tokens": 10},
        {"completion_tokens": 10},
        {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 99},
        {"prompt_tokens": True, "completion_tokens": 5, "total_tokens": 6},
    ],
)
def test_incomplete_usage_is_not_zero_filled(raw: dict[str, object]) -> None:
    """不完整或矛盾的计数不能成为可结算的免费用量。"""
    assert ai_service._normalize_usage(raw) is None


async def test_invalid_usage_keeps_reserved_budget(db: AsyncSession, test_user: User) -> None:
    """即使注入流绕过协议解析，消费边界也拒绝矛盾用量。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    await db.commit()

    async def stream(*args: object, **kwargs: object):
        yield UsageDelta(input_tokens=0, output_tokens=0, total_tokens=100)
        yield ModelCompleted()

    result = await AgentCoordinator(
        model_stream=stream,
        tool_registry=_web_search_registry(),
        budget=CoordinatorBudget(max_tokens=200000, max_cost_cny=Decimal("1")),
    ).run(run, db=db)
    assert result.status is AgentRunStatus.waiting_budget
    assert run.reserved_tokens > 0
    assert run.input_tokens == 0 and run.output_tokens == 0


async def test_special_price_reservation_and_unknown_breakdown(
    db: AsyncSession, test_user: User
) -> None:
    """预留取最贵输入/输出分类，缺少特殊用量拆分时不释放预留。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 2.0, "cached_input": 10.0, "reasoning": 20.0}
    await db.commit()
    limit = await budget_service.reserve_model_call(
        db,
        test_user,
        run,
        input_bound=100,
        policy=None,
        max_tokens=200000,
        max_cost_cny=Decimal("0.005"),
    )
    assert limit == 200
    assert run.reserved_cost_cny == Decimal("0.005")
    with pytest.raises(budget_service.BudgetExceededError, match="usage_unconfirmed"):
        await budget_service.settle_model_call(
            db, test_user, run, input_tokens=100, output_tokens=20
        )
    assert run.reserved_cost_cny == Decimal("0.005")


async def test_zero_or_invalid_settlement_cannot_clear_reservation(
    db: AsyncSession, test_user: User
) -> None:
    """结算服务自身校验计数，错误参数不能减少预算消费。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    await db.commit()
    await budget_service.reserve_model_call(
        db,
        test_user,
        run,
        input_bound=100,
        policy=None,
        max_tokens=200000,
        max_cost_cny=Decimal("1"),
    )
    with pytest.raises(budget_service.BudgetExceededError, match="usage_unconfirmed"):
        await budget_service.settle_model_call(
            db, test_user, run, input_tokens=-100, output_tokens=0
        )
    assert run.reserved_tokens > 0 and run.input_tokens == 0


async def test_special_usage_breakdown_settles_without_overcharging(
    db: AsyncSession, test_user: User
) -> None:
    """明细齐全时按对应历史单价计费并释放余量。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 2.0, "cached_input": 10.0, "reasoning": 20.0}
    await db.commit()
    await budget_service.reserve_model_call(
        db,
        test_user,
        run,
        input_bound=100,
        policy=None,
        max_tokens=200000,
        max_cost_cny=Decimal("0.005"),
    )
    await budget_service.settle_model_call(
        db,
        test_user,
        run,
        input_tokens=100,
        output_tokens=20,
        cached_input_tokens=60,
        reasoning_tokens=10,
    )
    assert run.estimated_cost_cny == Decimal("0.00086")
    assert run.reserved_tokens == 0 and run.reserved_cost_cny == 0


def test_normalized_usage_retains_provider_breakdown() -> None:
    """协议层保留供应商明细，不自行构造缓存或思考比例。"""
    usage = ai_service._normalize_usage(
        {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
            "prompt_tokens_details": {"cached_tokens": 60},
            "completion_tokens_details": {"reasoning_tokens": 10},
        }
    )
    assert usage is not None
    assert usage.cached_input_tokens == 60 and usage.reasoning_tokens == 10
