"""预算服务：用户/自动化/平台默认三层取 min，硬上限原子判定（phase-8 §3.3）。"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.automation import Automation, AutomationRun
from app.models.budget import UserBudget
from app.models.safety_event import SafetySeverity
from app.models.user import User
from app.services.governance.flag_service import record_safety_event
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


async def effective_budgets(
    db: AsyncSession,
    user: User,
    automation: Automation | None = None,
) -> tuple[int | None, Decimal | None, float]:
    """合并三层预算（数值取 min）：平台默认 ∩ 用户 ∩ 自动化。

    返回 (max_tokens, max_cost_cny, max_duration_seconds)；None 表示该维不限。
    用户月度金额限对单次 Run 取保守上界（单 Run 不得超过月限本身）；
    跨 Run 的月度总量由 check_budget_gate 在每次起跑时拦截。
    """

    budget = await db.get(UserBudget, str(user.id))
    max_tokens: int | None = settings.agent_default_max_tokens
    max_cost: Decimal | None = (
        Decimal(str(settings.agent_default_max_cost_cny))
        if settings.agent_default_max_cost_cny
        else None
    )
    if budget is not None:
        if budget.monthly_token_limit is not None:
            max_tokens = (
                budget.monthly_token_limit
                if max_tokens is None
                else min(max_tokens, budget.monthly_token_limit)
            )
        if budget.monthly_cost_cny_limit is not None:
            max_cost = (
                budget.monthly_cost_cny_limit
                if max_cost is None
                else min(max_cost, budget.monthly_cost_cny_limit)
            )
    if automation is not None and automation.budget_per_run_cny is not None:
        max_cost = (
            automation.budget_per_run_cny
            if max_cost is None
            else min(max_cost, automation.budget_per_run_cny)
        )
    return max_tokens, max_cost, float(settings.agent_default_max_duration_seconds)


def _lock_key(user_id: uuid.UUID) -> int:
    """同一用户的预算判定串行化（事务级咨询锁键）。"""

    return int(hashlib.sha1(f"budget:{user_id}".encode()).hexdigest()[:12], 16)


async def window_spend(db: AsyncSession, user_id: uuid.UUID, start: datetime) -> WindowSpend:
    """聚合窗口内 Run 的 token 与 CNY 成本（waiting 状态不计入）。"""

    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(AgentRun.input_tokens + AgentRun.output_tokens), 0),
                func.coalesce(func.sum(AgentRun.estimated_cost_cny), 0),
            ).where(
                AgentRun.user_id == user_id,
                AgentRun.created_at >= start,
                AgentRun.status != AgentRunStatus.waiting_budget,
            )
        )
    ).one()
    return WindowSpend(tokens=int(row[0]), cost_cny=Decimal(row[1]))


async def automation_for_run(db: AsyncSession, run_id: uuid.UUID) -> Automation | None:
    """取 Run 关联的自动化（经 automation_runs）；手动 Run 返回 None。"""

    row = await db.execute(
        select(Automation)
        .join(AutomationRun, AutomationRun.automation_id == Automation.id)
        .where(AutomationRun.agent_run_id == run_id)
    )
    return row.scalar_one_or_none()


async def _automation_spend(db: AsyncSession, automation_id: uuid.UUID, start: datetime) -> Decimal:
    """聚合自动化在窗口内的 Run 成本（经 automation_runs 关联）。"""

    row = await db.scalar(
        select(func.coalesce(func.sum(AgentRun.estimated_cost_cny), 0))
        .join(AutomationRun, AutomationRun.agent_run_id == AgentRun.id)
        .where(
            AutomationRun.automation_id == automation_id,
            AgentRun.created_at >= start,
            AgentRun.status != AgentRunStatus.waiting_budget,
        )
    )
    return Decimal(row or 0)


async def check_budget_gate(
    db: AsyncSession, user: User, automation: Automation | None = None
) -> None:
    """预算闸：软提醒推送 + 硬上限抛 BudgetExceededError 并落 safety_event。

    判定与聚合在同一事务内，以用户级咨询锁串行化——并发 Run 只有一个能过闸。
    """

    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _lock_key(user.id)})
    now = datetime.now(UTC)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    monthly = await window_spend(db, user.id, month_start)
    daily = await window_spend(db, user.id, day_start)

    budget = await db.get(UserBudget, str(user.id))
    warn_pct = budget.soft_warn_percent if budget is not None else 80

    async def _warn(scope: str, used: Decimal | int, limit: Decimal | int | None) -> None:
        if limit is not None and Decimal(str(limit)) > 0:
            ratio = Decimal(str(used)) / Decimal(str(limit)) * 100
            if ratio >= warn_pct:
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
        await record_safety_event(
            db,
            kind="budget_exceeded",
            severity=SafetySeverity.warning,
            user_id=user.id,
            tenant_id=user.tenant_id,
            subject_type="budget",
            subject_id=scope,
            detail={"used": str(used), "limit": str(limit)},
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
