"""预算服务：用户/自动化/平台默认三层取最小值，按用量检查硬上限。"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_FLOOR, Decimal, DecimalException, localcontext

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.agent_run import AgentModelCall, AgentRun, AgentRunStatus, AgentStep, AgentStepKind
from app.models.automation import Automation, AutomationRun
from app.models.budget import UserBudget
from app.models.model_config import ModelConfig
from app.models.safety_event import SafetyEvent, SafetySeverity
from app.models.user import User
from app.schemas.budget import UserBudgetResponse, UserBudgetUpdate
from app.services.governance import audit_service
from app.services.governance.flag_service import record_denial, record_safety_event
from app.services.governance.policy_service import EffectivePolicy
from app.services.push_service import send_to_user


class BudgetExceededError(Exception):
    """预算硬上限已到；新 Run 应进入 waiting_budget 而不是静默换模型。"""

    def __init__(self, scope: str, limit: str) -> None:
        super().__init__(f"{scope} 预算已达上限（{limit}）")
        self.scope = scope
        self.limit = limit


@dataclass(frozen=True, slots=True)
class WindowSpend:
    """一个预算窗口内的累计消耗。"""

    tokens: int
    cost_cny: Decimal


async def run_spend(db: AsyncSession, run: AgentRun) -> WindowSpend:
    """单 Run 限额使用逐调用账本的精度，旧 Run 无账本时才读取兼容汇总。"""
    row = (
        await db.execute(
            select(
                func.count(AgentModelCall.id),
                func.coalesce(func.sum(AgentModelCall.tokens), 0),
                func.coalesce(func.sum(AgentModelCall.cost_cny), 0),
            ).where(AgentModelCall.run_id == run.id)
        )
    ).one()
    if row[0]:
        return WindowSpend(int(row[1]), Decimal(row[2]))
    return WindowSpend(
        (run.input_tokens or 0) + (run.output_tokens or 0), run.estimated_cost_cny or Decimal("0")
    )


async def effective_budgets(
    db: AsyncSession,
    user: User,
    automation: Automation | None = None,
    *,
    policy: EffectivePolicy | None = None,
    run: AgentRun | None = None,
) -> tuple[int | None, Decimal | None, float]:
    """返回配置、策略、单次及用户/自动化窗口剩余预算的交集。"""
    budget = await db.get(UserBudget, str(user.id), populate_existing=True)
    monthly = await window_spend(db, user.id, default_month_start())
    daily = await window_spend(db, user.id, default_day_start())
    spent = await run_spend(db, run) if run else WindowSpend(0, Decimal("0"))
    spent_tokens, spent_cost = spent.tokens, spent.cost_cny
    tokens = [settings.agent_default_max_tokens - spent_tokens]
    costs = [Decimal(str(settings.agent_default_max_cost_cny)) - spent_cost]
    duration = float(settings.agent_default_max_duration_seconds)
    rules = policy.rules if policy else {}
    caps = rules.get("budgets") or {}
    limits = rules.get("limits") or {}
    if caps.get("max_tokens_per_run") is not None:
        tokens.append(caps["max_tokens_per_run"] - spent_tokens)
    if caps.get("max_cost_cny_per_run") is not None:
        costs.append(Decimal(str(caps["max_cost_cny_per_run"])) - spent_cost)
    if limits.get("max_duration_seconds") is not None:
        duration = min(duration, float(limits["max_duration_seconds"]))
    if budget is not None:
        if budget.monthly_token_limit is not None:
            tokens.append(budget.monthly_token_limit - monthly.tokens)
        if budget.monthly_cost_cny_limit is not None:
            costs.append(budget.monthly_cost_cny_limit - monthly.cost_cny)
        if budget.daily_cost_cny_limit is not None:
            costs.append(budget.daily_cost_cny_limit - daily.cost_cny)
    if automation is not None:
        if automation.budget_per_run_cny is not None:
            costs.append(automation.budget_per_run_cny - spent_cost)
        if automation.budget_daily_cny is not None:
            costs.append(
                automation.budget_daily_cny
                - await _automation_spend(db, automation.id, default_day_start())
            )
        if automation.budget_monthly_cny is not None:
            costs.append(
                automation.budget_monthly_cny
                - await _automation_spend(db, automation.id, default_month_start())
            )
    return max(0, min(tokens)), max(Decimal("0"), min(costs)), duration


def _lock_key(user_id: uuid.UUID) -> int:
    """同一用户的预算判定串行化（事务级咨询锁键）。"""

    return int(hashlib.sha1(f"budget:{user_id}".encode()).hexdigest()[:12], 16)


async def lock_user_budget(db: AsyncSession, user_id: uuid.UUID) -> None:
    """预算配置变更与调用预留使用同一把事务锁。"""
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _lock_key(user_id)})


async def get_user_budget(db: AsyncSession, user: User) -> UserBudgetResponse:
    """读取个人配置，未配置时仅受平台和策略限制。"""
    budget = await db.get(UserBudget, str(user.id), populate_existing=True)
    return UserBudgetResponse.model_validate(budget) if budget is not None else UserBudgetResponse()


async def save_user_budget(
    db: AsyncSession, user: User, request: UserBudgetUpdate
) -> UserBudgetResponse:
    """串行合并显式字段，保留零值和清空语义，并记录修改字段。"""
    await lock_user_budget(db, user.id)
    budget = await db.get(UserBudget, str(user.id), populate_existing=True)
    if budget is None:
        budget = UserBudget(user_id=str(user.id), soft_warn_percent=80)
        db.add(budget)
    for field in request.model_fields_set:
        setattr(budget, field, getattr(request, field))
    await audit_service.record(
        db,
        action="budget.update",
        actor=user,
        resource_type="user_budget",
        resource_id=str(user.id),
        outcome="success",
        detail={"fields": sorted(request.model_fields_set)},
    )
    await db.commit()
    return UserBudgetResponse.model_validate(budget)


async def window_spend(db: AsyncSession, user_id: uuid.UUID, start: datetime) -> WindowSpend:
    """按每次调用时间聚合已结算消费及未确认预留，兼容旧 Run 汇总。"""
    calls = (
        await db.execute(
            select(
                func.coalesce(func.sum(AgentModelCall.tokens), 0),
                func.coalesce(func.sum(AgentModelCall.cost_cny), 0),
            ).where(AgentModelCall.user_id == user_id, AgentModelCall.created_at >= start)
        )
    ).one()
    legacy = (
        await db.execute(
            select(
                func.coalesce(
                    func.sum(
                        AgentRun.input_tokens + AgentRun.output_tokens + AgentRun.reserved_tokens
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(AgentRun.estimated_cost_cny + AgentRun.reserved_cost_cny), 0
                ),
            ).where(
                AgentRun.user_id == user_id,
                AgentRun.created_at >= start,
                ~select(AgentModelCall.id).where(AgentModelCall.run_id == AgentRun.id).exists(),
            )
        )
    ).one()
    return WindowSpend(int(calls[0]) + int(legacy[0]), Decimal(calls[1]) + Decimal(legacy[1]))


async def automation_for_run(db: AsyncSession, run_id: uuid.UUID) -> Automation | None:
    """取 Run 关联的自动化（经 automation_runs）；手动 Run 返回 None。"""

    row = await db.execute(
        select(Automation)
        .join(AutomationRun, AutomationRun.automation_id == Automation.id)
        .where(AutomationRun.agent_run_id == run_id)
    )
    return row.scalar_one_or_none()


async def _automation_spend(db: AsyncSession, automation_id: uuid.UUID, start: datetime) -> Decimal:
    """自动化预算也按调用时间归集，恢复后的新窗口不沿用创建时间。"""
    calls = await db.scalar(
        select(func.coalesce(func.sum(AgentModelCall.cost_cny), 0)).where(
            AgentModelCall.automation_id == automation_id, AgentModelCall.created_at >= start
        )
    )
    legacy = await db.scalar(
        select(func.coalesce(func.sum(AgentRun.estimated_cost_cny + AgentRun.reserved_cost_cny), 0))
        .join(AutomationRun, AutomationRun.agent_run_id == AgentRun.id)
        .where(
            AutomationRun.automation_id == automation_id,
            AgentRun.created_at >= start,
            ~select(AgentModelCall.id).where(AgentModelCall.run_id == AgentRun.id).exists(),
        )
    )
    return Decimal(calls or 0) + Decimal(legacy or 0)


async def check_budget_gate(
    db: AsyncSession, user: User, automation: Automation | None = None, *, emit_events: bool = True
) -> None:
    """预算闸：软提醒推送 + 硬上限抛 BudgetExceededError 并落 safety_event。

    判定与聚合在同一事务内，以用户级咨询锁串行化。
    """

    await lock_user_budget(db, user.id)
    now = datetime.now(UTC)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    monthly = await window_spend(db, user.id, month_start)
    daily = await window_spend(db, user.id, day_start)

    budget = await db.get(UserBudget, str(user.id), populate_existing=True)
    warn_pct = budget.soft_warn_percent if budget is not None else 80

    async def _warn(scope: str, used: Decimal | int, limit: Decimal | int | None) -> None:
        if not emit_events:
            return
        if limit is not None and Decimal(str(limit)) > 0:
            ratio = Decimal(str(used)) / Decimal(str(limit)) * 100
            if ratio >= warn_pct:
                start = day_start if scope.startswith("daily") else month_start
                existing = await db.scalar(
                    select(SafetyEvent.id)
                    .where(
                        SafetyEvent.user_id == user.id,
                        SafetyEvent.kind == "budget_soft_warning",
                        SafetyEvent.subject_id == scope,
                        SafetyEvent.created_at >= start,
                    )
                    .limit(1)
                )
                if existing is not None:
                    return
                await record_safety_event(
                    db,
                    kind="budget_soft_warning",
                    severity=SafetySeverity.info,
                    user_id=user.id,
                    tenant_id=user.tenant_id,
                    subject_type="budget",
                    subject_id=scope,
                    detail={"used": str(used), "limit": str(limit)},
                )
                await send_to_user(
                    db,
                    user.id,
                    {
                        "type": "budget_soft_warning",
                        "scope": scope,
                        "used": str(used),
                        "limit": str(limit),
                    },
                )

    async def _block(scope: str, used: Decimal | int, limit: Decimal | int) -> None:
        if emit_events:
            await record_denial(
                db,
                kind="budget_exceeded",
                user=user,
                subject_type="budget",
                subject_id=scope,
                code=scope,
            )
        raise BudgetExceededError(scope, str(limit))

    if budget is not None:
        if budget.monthly_token_limit is not None and monthly.tokens >= budget.monthly_token_limit:
            await _block("monthly_tokens", monthly.tokens, budget.monthly_token_limit)
        await _warn("monthly_tokens", monthly.tokens, budget.monthly_token_limit)
        if (
            budget.monthly_cost_cny_limit is not None
            and monthly.cost_cny >= budget.monthly_cost_cny_limit
        ):
            await _block("monthly_cost", monthly.cost_cny, budget.monthly_cost_cny_limit)
        await _warn("monthly_cost", monthly.cost_cny, budget.monthly_cost_cny_limit)
        if (
            budget.daily_cost_cny_limit is not None
            and daily.cost_cny >= budget.daily_cost_cny_limit
        ):
            await _block("daily_cost", daily.cost_cny, budget.daily_cost_cny_limit)
        await _warn("daily_cost", daily.cost_cny, budget.daily_cost_cny_limit)

    if automation is not None:
        if automation.budget_daily_cny is not None:
            auto_daily = await _automation_spend(db, automation.id, day_start)
            if auto_daily >= automation.budget_daily_cny:
                await _block("automation_daily", auto_daily, automation.budget_daily_cny)
        if automation.budget_monthly_cny is not None:
            auto_monthly = await _automation_spend(db, automation.id, month_start)
            if auto_monthly >= automation.budget_monthly_cny:
                await _block("automation_monthly", auto_monthly, automation.budget_monthly_cny)


def default_month_start(now: datetime | None = None) -> datetime:
    """返回当月起点（测试注入时间用）。"""

    moment = now or datetime.now(UTC)
    return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def default_day_start(now: datetime | None = None) -> datetime:
    """返回当日起点。"""

    moment = now or datetime.now(UTC)
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


__all__ = [
    "BudgetExceededError",
    "WindowSpend",
    "automation_for_run",
    "check_budget_gate",
    "default_day_start",
    "default_month_start",
    "effective_budgets",
    "window_spend",
]


async def check_step_budget(
    db: AsyncSession,
    user: User,
    run: AgentRun,
    *,
    policy: EffectivePolicy | None,
    emit_events: bool = False,
    lock_model: bool = False,
) -> tuple[int | None, Decimal | None, float]:
    """不扣减地校验当前Step剩余额度；不通知路径不提交调用方事务。"""
    automation = await automation_for_run(db, run.id)
    await check_budget_gate(db, user, automation, emit_events=emit_events)
    await lock_user_budget(db, user.id)
    tokens, cost, duration = await effective_budgets(db, user, automation, policy=policy, run=run)
    concurrency = (policy.rules.get("limits") or {}).get("max_concurrency") if policy else None
    if concurrency is not None:
        active = await db.scalar(
            select(func.count(AgentRun.id)).where(
                AgentRun.user_id == user.id,
                AgentRun.id != run.id,
                or_(AgentRun.reserved_tokens > 0, AgentRun.status == AgentRunStatus.running),
            )
        )
        if (active or 0) >= concurrency:
            raise BudgetExceededError("concurrency", str(concurrency))
    model_config = await db.get(ModelConfig, run.model, populate_existing=True)
    if model_config is not None and model_config.daily_token_limit is not None:
        if lock_model:
            model_key = int(hashlib.sha1(f"model-budget:{run.model}".encode()).hexdigest()[:12], 16)
            await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": model_key})
        model_used = await db.scalar(
            select(func.coalesce(func.sum(AgentModelCall.tokens), 0)).where(
                AgentModelCall.model_key == run.model,
                AgentModelCall.created_at >= default_day_start(),
            )
        )
        if int(model_used or 0) >= model_config.daily_token_limit:
            raise BudgetExceededError("model_call", "模型每日 token 预算已耗尽")
        tokens = min(tokens or 0, model_config.daily_token_limit - int(model_used or 0))
    if tokens is not None and tokens <= 0:
        raise BudgetExceededError("step_tokens", "剩余token已耗尽")
    if cost is not None and cost <= 0:
        raise BudgetExceededError("step_cost", "剩余金额已耗尽")
    elapsed = await db.scalar(
        select(
            func.coalesce(
                func.sum(func.extract("epoch", AgentStep.finished_at - AgentStep.started_at)), 0
            )
        ).where(
            AgentStep.run_id == run.id,
            AgentStep.kind.in_([AgentStepKind.model, AgentStepKind.tool]),
            AgentStep.started_at.is_not(None),
            AgentStep.finished_at.is_not(None),
        )
    )
    if float(elapsed or 0) >= duration:
        raise BudgetExceededError("step_duration", "活动执行时长已耗尽")
    return tokens, cost, duration


async def check_model_admission(
    db: AsyncSession,
    user: User,
    run: AgentRun,
    *,
    input_bound: int,
    policy: EffectivePolicy | None,
    max_tokens: int | None = None,
    max_cost_cny: Decimal | None = None,
    emit_events: bool = False,
) -> tuple[int, Decimal]:
    """计算同一准入条件下的输出上限和CNY预留，供执行及恢复共用。"""
    from app.services.governance import cost_service

    tokens, cost, _ = await check_step_budget(
        db, user, run, policy=policy, emit_events=emit_events, lock_model=True
    )
    spent = await run_spend(db, run)
    if max_tokens is not None:
        tokens = min(tokens or 0, max_tokens - spent.tokens)
    if max_cost_cny is not None:
        cost = min(cost or Decimal("0"), max_cost_cny - spent.cost_cny)
    prices = run.model_prices
    if not prices or prices.get("input") is None or prices.get("output") is None:
        raise BudgetExceededError("price_unknown", "缺少可核验模型单价")
    try:
        with localcontext(prec=400):
            if cost is not None:
                cost = cost.quantize(Decimal("0.000000001"), rounding=ROUND_FLOOR)
            reserve_prices = cost_service.text_reservation_prices(prices)
            input_cost = cost_service.estimate_cny(reserve_prices, input_bound, 0)
            output = min(4096, (tokens or 0) - input_bound)
            output_price = Decimal(str(reserve_prices["output"])) / Decimal("1000000")
            if cost is not None:
                if input_cost > cost:
                    output = 0
                elif output_price > 0:
                    output = min(output, int((cost - input_cost) / output_price))
            if output < 1:
                raise BudgetExceededError("model_call", "剩余预算不足以发起调用")
            return output, cost_service.estimate_cny(reserve_prices, input_bound, output)
    except (ValueError, DecimalException) as error:
        raise BudgetExceededError("price_invalid", "模型价格或金额超出表示范围") from error


async def reserve_model_call(
    db: AsyncSession,
    user: User,
    run: AgentRun,
    *,
    input_bound: int,
    policy: EffectivePolicy | None,
    max_tokens: int | None,
    max_cost_cny: Decimal | None,
) -> int:
    """调用前在用户锁内持久预留最大支出，返回上游输出 token 上限。"""
    if run.user_id != user.id:
        raise BudgetExceededError("reservation_owner", "预留归属不匹配")
    with db.no_autoflush:
        await lock_user_budget(db, user.id)
        await db.refresh(
            run,
            [
                "status",
                "input_tokens",
                "output_tokens",
                "estimated_cost_cny",
                "reserved_tokens",
                "reserved_cost_cny",
            ],
        )
    if run.status in {AgentRunStatus.succeeded, AgentRunStatus.failed, AgentRunStatus.cancelled}:
        raise BudgetExceededError("run_not_executable", "Run 已结束")
    if (run.reserved_tokens or 0) or (run.reserved_cost_cny or 0):
        raise BudgetExceededError("usage_unconfirmed", "等待供应商用量核对")
    output, reservation_cost = await check_model_admission(
        db,
        user,
        run,
        input_bound=input_bound,
        policy=policy,
        max_tokens=max_tokens,
        max_cost_cny=max_cost_cny,
        emit_events=True,
    )
    automation = await automation_for_run(db, run.id)
    existing = await db.scalar(
        select(AgentModelCall.id).where(AgentModelCall.run_id == run.id).limit(1)
    )
    if existing is None and (
        (run.input_tokens or 0) + (run.output_tokens or 0) or run.estimated_cost_cny
    ):
        db.add(
            AgentModelCall(
                run_id=run.id,
                user_id=user.id,
                model_key=run.model,
                assistant_id=run.assistant_id,
                automation_id=automation.id if automation else None,
                tokens=(run.input_tokens or 0) + (run.output_tokens or 0),
                cost_cny=run.estimated_cost_cny or Decimal("0"),
                settled=True,
                created_at=run.created_at,
            )
        )
    run.status = AgentRunStatus.running
    run.reserved_tokens = input_bound + output
    run.reserved_cost_cny = reservation_cost
    db.add(
        AgentModelCall(
            run_id=run.id,
            user_id=user.id,
            model_key=run.model,
            assistant_id=run.assistant_id,
            automation_id=automation.id if automation else None,
            tokens=run.reserved_tokens,
            cost_cny=run.reserved_cost_cny,
            settled=False,
        )
    )
    await db.commit()
    return output


async def settle_model_call(
    db: AsyncSession,
    user: User,
    run: AgentRun,
    *,
    input_tokens: int,
    output_tokens: int,
    cached_input_tokens: int | None = None,
    reasoning_tokens: int | None = None,
) -> None:
    """只以完整供应商用量结算；未知消费继续占用预留。"""
    from app.services.governance import cost_service

    try:
        cost = cost_service.usage_cost_cny(
            run.model_prices,
            input_tokens,
            output_tokens,
            cached_input_tokens=cached_input_tokens,
            reasoning_tokens=reasoning_tokens,
        )
    except ValueError as error:
        raise BudgetExceededError("usage_unconfirmed", str(error)) from error
    if run.user_id != user.id:
        raise BudgetExceededError("reservation_owner", "预留归属不匹配")
    await lock_user_budget(db, user.id)
    call = await db.scalar(
        select(AgentModelCall)
        .where(AgentModelCall.run_id == run.id, AgentModelCall.settled.is_(False))
        .with_for_update()
    )
    if call is None:
        raise BudgetExceededError("reservation_missing", "调用预留不存在")
    if input_tokens + output_tokens > call.tokens or cost > call.cost_cny:
        call.tokens = max(call.tokens, input_tokens + output_tokens)
        call.cost_cny = max(call.cost_cny, cost)
        run.reserved_tokens = call.tokens
        run.reserved_cost_cny = call.cost_cny
        await db.commit()
        raise BudgetExceededError("usage_bound_exceeded", "供应商用量超过已声明上界，待核对")
    run.input_tokens = (run.input_tokens or 0) + input_tokens
    run.output_tokens = (run.output_tokens or 0) + output_tokens
    run.estimated_cost_cny = (run.estimated_cost_cny or Decimal("0")) + cost
    call.tokens = input_tokens + output_tokens
    call.cost_cny = cost
    call.settled = True
    run.reserved_tokens = 0
    run.reserved_cost_cny = Decimal("0")
    await db.commit()
