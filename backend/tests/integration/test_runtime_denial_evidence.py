"""运行硬限与失效策略引用的拒绝证据。"""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRunStatus
from app.models.safety_event import SafetyEvent
from app.models.user import User
from app.services.agent.coordinator import AgentCoordinator, CoordinatorBudget
from app.services.ai_service import ModelCompleted
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_kill_switch import _ModelScript, _persisted_run, _web_search_registry


async def test_run_token_hard_limit_has_durable_denial_evidence(
    db: AsyncSession, test_user: User
) -> None:
    """单 Run 硬限与用户窗口硬限一样留下安全事件。"""
    run = await _persisted_run(db, test_user)
    run.input_tokens = 100
    run.model_prices = {"input": 1.0, "output": 1.0}
    await db.commit()
    script = _ModelScript([[ModelCompleted()]])
    result = await AgentCoordinator(
        model_stream=script,
        tool_registry=_web_search_registry(),
        budget=CoordinatorBudget(max_tokens=100, max_cost_cny=Decimal("1")),
    ).run(run, db=db)
    assert result.status is AgentRunStatus.waiting_budget and script.calls == 0
    assert (
        await db.scalar(
            select(SafetyEvent.id).where(
                SafetyEvent.kind == "budget_exceeded", SafetyEvent.subject_id == str(run.id)
            )
        )
        is not None
    )


async def test_invalid_policy_reference_has_durable_denial_evidence(
    db: AsyncSession, test_user: User
) -> None:
    """错误历史版本拒绝运行，同时保留排障所需的安全事件。"""
    run = await _persisted_run(db, test_user)
    run.policy_version_ids = {"platform": 9999999}
    await db.commit()
    script = _ModelScript([[ModelCompleted()]])
    result = await AgentCoordinator(model_stream=script, tool_registry=_web_search_registry()).run(
        run, db=db
    )
    assert result.status is AgentRunStatus.failed and script.calls == 0
    assert (
        await db.scalar(
            select(SafetyEvent.id).where(
                SafetyEvent.kind == "policy_denied", SafetyEvent.subject_id == str(run.id)
            )
        )
        is not None
    )
