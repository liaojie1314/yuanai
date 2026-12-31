"""预算与成本纯函数测试。"""

from decimal import Decimal

from app.services.governance.cost_service import cny_to_usd_metrics, estimate_cny


def test_estimate_cny_basic() -> None:
    prices = {"input": 1.0, "output": 2.0}
    # 100 万输入 token @1 元/Mtok = 1 元；50 万输出 @2 元/Mtok = 1 元
    cost = estimate_cny(prices, 1_000_000, 500_000)
    assert cost == Decimal("2")


def test_estimate_cny_missing_prices_is_zero() -> None:
    assert estimate_cny(None, 1_000_000, 1_000_000) == Decimal("0")
    assert estimate_cny({"input": None, "output": None}, 100, 100) == Decimal("0")


def test_estimate_cny_small_amounts_keep_precision() -> None:
    prices = {"input": 3.0, "output": 6.0}
    cost = estimate_cny(prices, 1000, 1000)
    assert cost == Decimal("1000") * Decimal("3") / Decimal("1_000_000") + Decimal(
        "1000"
    ) * Decimal("6") / Decimal("1_000_000")


def test_cny_to_usd_metrics_default_fx() -> None:
    # 默认汇率 7.2：7.2 元 = 1 美元
    assert abs(cny_to_usd_metrics(Decimal("7.2")) - 1.0) < 1e-9
    assert abs(cny_to_usd_metrics(Decimal("14.4")) - 2.0) < 1e-9


def test_cny_to_usd_metrics_zero_and_negative_guard() -> None:
    assert cny_to_usd_metrics(Decimal("0")) == 0.0
