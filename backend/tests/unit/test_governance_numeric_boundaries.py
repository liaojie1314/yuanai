"""治理数值必须在配置边界拒绝，不能泄漏转换或 Decimal 精度异常。"""

from decimal import Decimal, localcontext

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.admin.models import ModelConfigPatch, PricePutRequest
from app.models.user import User
from app.services.governance import (
    budget_service,
    cost_service,
    model_registry_service,
    policy_service,
)
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_kill_switch import _persisted_run


@pytest.mark.parametrize(
    "rules",
    [
        {"budgets": {"max_tokens_per_run": 10**400}},
        {"budgets": {"max_cost_cny_per_run": 10**400}},
        {"limits": {"max_duration_seconds": 10**400}},
        {"limits": {"max_steps": 32768}},
        {"limits": {"max_concurrency": 2**31}},
    ],
)
def test_unrepresentable_policy_values_return_validation_errors(rules: dict) -> None:
    """巨大 JSON 整数不应先转换成 float。"""
    assert policy_service.validate_rules(rules)


@pytest.mark.parametrize("price", [10**400, 1e300, 1e9])
def test_unrepresentable_prices_rejected_in_api_and_service(price: int | float) -> None:
    """价格不能越过账本金额表示范围。"""
    with pytest.raises(ValueError, match="MODEL_PRICE_INVALID"):
        model_registry_service.validate_prices({"input": price, "output": 1.0})
    with pytest.raises(ValidationError):
        PricePutRequest(input=price, output=1.0)


def test_model_daily_limit_respects_database_integer_range() -> None:
    """模型日额写入前拒绝 PostgreSQL Integer 无法表示的值。"""
    with pytest.raises(ValidationError):
        ModelConfigPatch(daily_token_limit=2**31)


def test_cost_rounding_uses_local_precision_and_preserves_tiny_charge() -> None:
    """调用方低精度不能破坏计费，极小增量仍保守进位。"""
    prices = {"input": 1.0, "output": 1e-300}
    with localcontext(prec=6):
        assert cost_service.estimate_cny(prices, 1_000_000, 1) == Decimal("1.000000001")
        assert cost_service.usage_cost_cny(prices, 1_000_000, 1) == Decimal("1.000000001")


@pytest.mark.parametrize("tokens", [2**31, 10**400])
def test_unrepresentable_usage_is_validation_error(tokens: int) -> None:
    """供应商计数超过账本 Integer 时保留预留所需的稳定拒绝。"""
    with pytest.raises(ValueError):
        cost_service.usage_cost_cny({"input": 1.0, "output": 1.0}, tokens, 0)


def test_cost_exceeding_run_numeric_range_is_validation_error() -> None:
    """账本与 Run 汇总的最窄金额范围不能被 Decimal 转换异常代替。"""
    with pytest.raises(ValueError, match="MODEL_COST_INVALID"):
        cost_service.estimate_cny({"input": 999_999_999.0, "output": 0.0}, 1_000_000, 0)


async def test_invalid_saved_price_becomes_budget_wait(db: AsyncSession, test_user: User) -> None:
    """已保存的非法旧价格不能让恢复和调用预留崩溃或产生上游请求。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1e300, "output": 1.0}
    await db.commit()
    with pytest.raises(budget_service.BudgetExceededError, match="price_invalid"):
        await budget_service.check_model_admission(db, test_user, run, input_bound=100, policy=None)
    assert run.reserved_tokens == 0
