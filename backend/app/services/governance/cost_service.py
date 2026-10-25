"""成本核算：价格 × token → CNY，以及 USD 指标折算（phase-8 §5.2）。"""

from __future__ import annotations

from decimal import Decimal

from app.core.config import settings

# per-Mtok 单价换算系数
_PER_MTOK = Decimal("1_000_000")


def estimate_cny(
    prices: dict[str, float | None] | None,
    input_tokens: int,
    output_tokens: int,
) -> Decimal:
    """按当前价格版本估算一段增量的 CNY 成本；无价键按 0 计（诚实缺价见指标侧）。

    cached_input/reasoning 等键在 provider 未回报用量前无法区分，全部并入
    input 档计价——与账单对账值分开保存是后续工作（见 spec 取舍）。
    """

    if not prices:
        return Decimal("0")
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
