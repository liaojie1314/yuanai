"""成本核算：价格 × token → CNY，以及 USD 指标折算。"""

from __future__ import annotations

from decimal import ROUND_CEILING, Decimal, localcontext

from app.core.config import settings

# 每百万 token 单价的换算系数
_PER_MTOK = Decimal("1_000_000")


def _validate_tokens(input_tokens: int, output_tokens: int) -> None:
    """计数及合计必须可存入账本的 Integer 列。"""
    if (
        any(type(value) is not int or value < 0 for value in (input_tokens, output_tokens))
        or input_tokens + output_tokens > 2**31 - 1
    ):
        raise ValueError("用量计数无效")


def _round_cost(cost: Decimal) -> Decimal:
    """按账本精度向上取整，同时保护 Run 较窄的金额汇总列。"""
    if not cost.is_finite() or cost < 0 or cost > Decimal("999999.999999"):
        raise ValueError("MODEL_COST_INVALID")
    return cost.quantize(Decimal("0.000000001"), rounding=ROUND_CEILING)


def estimate_cny(
    prices: dict[str, float | None] | None,
    input_tokens: int,
    output_tokens: int,
) -> Decimal:
    """按给定价格估算一段 token 增量的 CNY 成本；未提供的单价不计成本。

    只按 input/output 两类单价计价，不区分缓存或思考用量。
    """

    _validate_tokens(input_tokens, output_tokens)
    if not prices:
        return Decimal("0")
    from app.services.governance.model_registry_service import validate_prices

    validate_prices(prices)
    input_price = prices.get("input")
    output_price = prices.get("output")
    # 保留 IEEE 754 最小正值与正常金额相加后的微小收费，不继承调用方精度。
    with localcontext(prec=400):
        cost = Decimal("0")
        if input_price is not None and input_tokens:
            cost += Decimal(str(input_price)) * Decimal(input_tokens) / _PER_MTOK
        if output_price is not None and output_tokens:
            cost += Decimal(str(output_price)) * Decimal(output_tokens) / _PER_MTOK
        return _round_cost(cost)


def cny_to_usd_metrics(cost_cny: Decimal) -> float:
    """把 CNY 成本增量折算成 USD 指标值（汇率可配，默认 7.2）。"""

    fx = Decimal(str(settings.fx_cny_per_usd))
    if fx <= 0:
        return 0.0
    return float(cost_cny / fx)


def text_reservation_prices(prices: dict[str, float | None]) -> dict[str, float | None]:
    """按已配置的最高文本分类单价预留，避免缓存/思考价格高于基础价。"""
    from app.services.governance.model_registry_service import validate_prices

    validate_prices(prices)
    if prices.get("input") is None or prices.get("output") is None:
        raise ValueError("文本单价未知")
    return {
        "input": max(
            value for key in ("input", "cached_input") if (value := prices.get(key)) is not None
        ),
        "output": max(
            value for key in ("output", "reasoning") if (value := prices.get(key)) is not None
        ),
    }


def usage_cost_cny(
    prices: dict[str, float | None] | None,
    input_tokens: int,
    output_tokens: int,
    *,
    cached_input_tokens: int | None = None,
    reasoning_tokens: int | None = None,
) -> Decimal:
    """按供应商完整分类计数结算；计数未知或非法时拒绝而不是填零。"""
    if not prices:
        raise ValueError("文本单价未知")
    text_reservation_prices(prices)
    _validate_tokens(input_tokens, output_tokens)
    with localcontext(prec=400):
        cost = Decimal("0")
        for base, special, total, detail in (
            ("input", "cached_input", input_tokens, cached_input_tokens),
            ("output", "reasoning", output_tokens, reasoning_tokens),
        ):
            base_rate = Decimal(str(prices[base]))
            special_rate = (
                Decimal(str(prices[special])) if prices.get(special) is not None else base_rate
            )
            if detail is None:
                if special_rate != base_rate:
                    raise ValueError("特殊计价缺少用量明细")
                detail = 0
            if type(detail) is not int or detail < 0 or detail > total:
                raise ValueError("用量明细无效")
            cost += (base_rate * (total - detail) + special_rate * detail) / _PER_MTOK
        return _round_cost(cost)
