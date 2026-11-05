"""成本核算：价格 × token → CNY，以及 USD 指标折算。"""

from __future__ import annotations

from decimal import Decimal

from app.core.config import settings

# 每百万 token 单价的换算系数
_PER_MTOK = Decimal("1_000_000")


def estimate_cny(
    prices: dict[str, float | None] | None,
    input_tokens: int,
    output_tokens: int,
) -> Decimal:
    """按给定价格估算一段 token 增量的 CNY 成本；未提供的单价不计成本。

    只按 input/output 两类单价计价，不区分缓存或思考用量。
    """

    if not prices:
        return Decimal("0")
    from app.services.governance.model_registry_service import validate_prices

    validate_prices(prices)
    input_price = prices.get("input")
    output_price = prices.get("output")
    cost = Decimal("0")
    if input_price is not None and input_tokens:
        cost += Decimal(str(input_price)) * Decimal(input_tokens) / _PER_MTOK
    if output_price is not None and output_tokens:
        cost += Decimal(str(output_price)) * Decimal(output_tokens) / _PER_MTOK
    return cost


def cny_to_usd_metrics(cost_cny: Decimal) -> float:
    """把 CNY 成本增量折算成 USD 指标值（汇率可配，默认 7.2）。"""

    fx = Decimal(str(settings.fx_cny_per_usd))
    if fx <= 0:
        return 0.0
    return float(cost_cny / fx)
