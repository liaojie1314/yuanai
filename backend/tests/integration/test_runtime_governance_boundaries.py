"""真实数据库上的运行治理拒绝边界与消费侧回归。"""

from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.models.agent_run import AgentRunStatus
from app.models.budget import UserBudget
from app.models.policy import PolicyScope, PolicyVersion
from app.services.agent.coordinator import AgentCoordinator
from app.services.ai_service import ContentDelta, ModelCompleted
from app.services.governance import budget_service, flag_service, policy_service
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_budget_enforcement import _run_row
from tests.integration.test_kill_switch import (
    _ModelScript,
    _persisted_run,
    _tool_round,
    _web_search_registry,
)


@pytest.fixture(autouse=True)
def _clear_flags() -> None:
    flag_service.reset_cache()


async def test_queued_run_observes_personal_pause(db: AsyncSession, test_user: User) -> None:
    """入队后暂停也必须在首次模型调用前生效。"""
    run = await _persisted_run(db, test_user)
    test_user.agent_paused = True
    await db.commit()
    script = _ModelScript([[ContentDelta(token="禁止执行"), ModelCompleted()]])
    result = await AgentCoordinator(model_stream=script, tool_registry=_web_search_registry()).run(
        run, db=db
    )
    assert result.status is AgentRunStatus.waiting_input
    assert script.calls == 0


async def test_hard_policy_denial_never_requests_approval(
    db: AsyncSession, test_user: User
) -> None:
    """平台禁止的工具没有普通审批解禁入口。"""
    db.add(
        PolicyVersion(
            scope=PolicyScope.platform.value, version=1, rules={"denied_tools": ["web_search"]}
        )
    )
    await db.commit()
    run = await _persisted_run(db, test_user)
    script = _ModelScript([_tool_round()])
    result = await AgentCoordinator(model_stream=script, tool_registry=_web_search_registry()).run(
        run, db=db
    )
    assert result.status is AgentRunStatus.failed
    assert result.error_code is not None
    assert result.error_code.value != "TOOL_APPROVAL_REQUIRED"


async def test_execution_consumes_pinned_policy(db: AsyncSession, test_user: User) -> None:
    """排队期间发布的新策略不得替换已保存的策略集合。"""
    old = PolicyVersion(scope=PolicyScope.platform.value, version=1, rules={"denied_tools": []})
    db.add(old)
    await db.flush()
    run = await _persisted_run(db, test_user)
    run.policy_version_ids = {"platform": old.id}
    db.add(
        PolicyVersion(
            scope=PolicyScope.platform.value, version=2, rules={"denied_tools": ["web_search"]}
        )
    )
    await db.commit()
    script = _ModelScript([_tool_round(), [ContentDelta(token="完成"), ModelCompleted()]])
    result = await AgentCoordinator(model_stream=script, tool_registry=_web_search_registry()).run(
        run, db=db
    )
    assert result.status is AgentRunStatus.succeeded


async def test_effective_budget_is_remaining_not_entire_limit(
    db: AsyncSession, test_user: User
) -> None:
    """本月已有消费必须先扣除，日限与月限共同约束剩余额度。"""
    run = await _run_row(db, test_user, cost_cny=Decimal("9.9"))
    run.input_tokens = 900
    db.add(
        UserBudget(
            user_id=str(test_user.id),
            monthly_token_limit=1000,
            monthly_cost_cny_limit=Decimal("10"),
            daily_cost_cny_limit=Decimal("9.95"),
        )
    )
    await db.commit()
    tokens, cost, _ = await budget_service.effective_budgets(db, test_user)
    assert tokens == 100
    assert cost == Decimal("0.05")


@pytest.mark.parametrize(
    "rules",
    [
        {"limits": {"max_steps": -1}},
        {"limits": {"max_concurrency": True}},
        {"limits": {"unknown": 3}},
        {"budgets": {"max_cost_cny_per_run": float("inf")}},
        {"budgets": {"max_tokens_per_run": "100"}},
        {"budgets": {"max_tokens_per_run": 1.5}},
    ],
)
def test_policy_nested_values_are_validated(rules: dict[str, object]) -> None:
    """不合法的嵌套配置在写入前拒绝。"""
    assert policy_service.validate_rules(rules)


async def test_concurrent_reservations_consume_shared_remaining_balance(
    db: AsyncSession, test_user: User
) -> None:
    """两个独立会话真实预留后，第二次调用只拿到余额且结算释放差额。"""
    import asyncio

    from app.models.agent_run import AgentRun
    from tests.conftest import TestSessionLocal

    first = await _run_row(db, test_user, status=AgentRunStatus.queued)
    second = await _run_row(db, test_user, status=AgentRunStatus.queued)
    for run in (first, second):
        run.model_prices = {"input": 1.0, "output": 1000.0}
    db.add(UserBudget(user_id=str(test_user.id), daily_cost_cny_limit=Decimal("0.01")))
    await db.commit()

    async def reserve(run_id: object) -> int:
        async with TestSessionLocal() as session:
            row = await session.get(AgentRun, run_id)
            owner = await session.get(User, test_user.id)
            assert row is not None and owner is not None
            return await budget_service.reserve_model_call(
                session,
                owner,
                row,
                input_bound=100,
                policy=None,
                max_tokens=10000,
                max_cost_cny=Decimal("1"),
            )

    results = await asyncio.gather(reserve(first.id), reserve(second.id), return_exceptions=True)
    assert sum(isinstance(result, int) for result in results) == 1
    assert sum(isinstance(result, budget_service.BudgetExceededError) for result in results) == 1
    await db.refresh(first)
    await db.refresh(second)
    reserved = first if first.reserved_tokens else second
    spend = await budget_service.window_spend(db, test_user.id, budget_service.default_day_start())
    assert Decimal("0") < spend.cost_cny <= Decimal("0.01")
    await budget_service.settle_model_call(
        db, test_user, reserved, input_tokens=50, output_tokens=5
    )
    spend = await budget_service.window_spend(db, test_user.id, budget_service.default_day_start())
    assert spend.cost_cny == Decimal("0.00505")
    other = second if reserved.id == first.id else first
    assert await reserve(other.id) == 4


async def test_unknown_price_blocks_before_upstream_and_reservation_survives_retry(
    db: AsyncSession, test_user: User
) -> None:
    """无价不能当免费；未结算的调用不能被重试清零。"""
    run = await _run_row(db, test_user, status=AgentRunStatus.queued)
    with pytest.raises(budget_service.BudgetExceededError, match="price_unknown"):
        await budget_service.reserve_model_call(
            db,
            test_user,
            run,
            input_bound=1,
            policy=None,
            max_tokens=10000,
            max_cost_cny=Decimal("1"),
        )
    run.model_prices = {"input": 1.0, "output": 1.0}
    await budget_service.reserve_model_call(
        db,
        test_user,
        run,
        input_bound=100,
        policy=None,
        max_tokens=10000,
        max_cost_cny=Decimal("1"),
    )
    before = run.reserved_cost_cny
    with pytest.raises(budget_service.BudgetExceededError, match="usage_unconfirmed"):
        await budget_service.reserve_model_call(
            db,
            test_user,
            run,
            input_bound=1,
            policy=None,
            max_tokens=10000,
            max_cost_cny=Decimal("1"),
        )
    assert run.reserved_cost_cny == before


async def test_flag_broadcast_occurs_after_commit_and_redis_outage_refreshes(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真实 Redis 配合独立 DB 会话覆盖未提交写入窗口及 Redis 故障。"""
    from redis.asyncio import Redis

    from app.models.feature_flag import FeatureFlag
    from tests.conftest import TestSessionLocal

    redis = Redis.from_url("redis://localhost:6379/1", decode_responses=True)
    monkeypatch.setattr(flag_service, "redis_client", redis)
    try:
        await flag_service.upsert_flag(db, "tool.web_search.disabled", enabled=False)
        await db.commit()
        before = await redis.get(flag_service.VERSION_KEY)
        async with TestSessionLocal() as writer:
            await flag_service.upsert_flag(writer, "tool.web_search.disabled", enabled=True)
            assert await redis.get(flag_service.VERSION_KEY) == before
            assert not await flag_service.enabled(db, "tool.web_search.disabled", test_user)
            await writer.commit()
        assert await redis.get(flag_service.VERSION_KEY) != before
        assert await flag_service.enabled(db, "tool.web_search.disabled", test_user)
        async with TestSessionLocal() as writer:
            row = await writer.get(FeatureFlag, "tool.web_search.disabled")
            assert row is not None
            row.enabled = False
            await writer.commit()

        async def unavailable() -> str | None:
            return None

        monkeypatch.setattr(flag_service, "_redis_get_version", unavailable)
        assert not await flag_service.enabled(db, "tool.web_search.disabled", test_user)
    finally:
        await redis.aclose()


async def test_bad_pinned_policy_rejected(db: AsyncSession, test_user: User) -> None:
    """伪造/缺失历史版本不能退回当前策略。"""
    run = await _persisted_run(db, test_user)
    run.policy_version_ids = {"platform": 999999}
    script = _ModelScript([[ContentDelta(token="禁止"), ModelCompleted()]])
    result = await AgentCoordinator(model_stream=script, tool_registry=_web_search_registry()).run(
        run, db=db
    )
    assert result.status is AgentRunStatus.failed
    assert script.calls == 0


async def test_denial_evidence_survives_outer_rollback(db: AsyncSession, test_user: User) -> None:
    """拒绝的安全事件与审计不会随 HTTP 事务回滚。"""
    from sqlalchemy import select

    from app.models.audit import AuditEvent
    from app.models.safety_event import SafetyEvent

    await flag_service.record_denial(
        db,
        kind="policy_denied",
        user=test_user,
        subject_type="tool",
        subject_id="blocked",
        code="TOOL_DENIED",
    )
    await db.rollback()
    assert await db.scalar(select(SafetyEvent.id).where(SafetyEvent.subject_id == "blocked"))
    assert await db.scalar(select(AuditEvent.id).where(AuditEvent.resource_id == "blocked"))


@pytest.mark.parametrize("price", [-1, float("nan"), float("inf"), True, "1"])
def test_invalid_prices_rejected_by_service(price: object) -> None:
    """服务计费边界拒绝非法价格。"""
    from app.services.governance import model_registry_service

    with pytest.raises(ValueError, match="MODEL_PRICE_INVALID"):
        model_registry_service.validate_prices({"input": price, "output": 1.0})


async def test_audit_mixed_hash_versions_preserve_legacy_and_protect_role(
    db: AsyncSession, test_user: User
) -> None:
    """历史链继续可验，新记录角色字段受哈希保护。"""
    from datetime import UTC, datetime

    from sqlalchemy import select

    from app.models.audit import AuditEvent
    from app.services.governance import audit_service

    now = datetime.now(UTC)
    fields = audit_service.canonical_fields(
        prev_hash=audit_service.GENESIS_HASH,
        action="legacy",
        actor_user_id=str(test_user.id),
        actor_role="user",
        hash_version=1,
        tenant_id=str(test_user.tenant_id),
        occurred_at=now.isoformat(),
    )
    db.add(
        AuditEvent(
            action="legacy",
            actor_user_id=test_user.id,
            actor_role="user",
            tenant_id=test_user.tenant_id,
            occurred_at=now,
            prev_hash=audit_service.GENESIS_HASH,
            hash_version=1,
            hash=audit_service.hash_event(fields),
        )
    )
    await db.commit()
    await audit_service.record(db, action="current", actor=test_user)
    await db.commit()
    assert await audit_service.verify_chain(db)
    row = await db.scalar(select(AuditEvent).where(AuditEvent.action == "current"))
    assert row is not None and row.hash_version == 2
    fields = audit_service.canonical_fields(
        prev_hash=row.prev_hash,
        action=row.action,
        actor_user_id=str(row.actor_user_id),
        actor_role="platform_admin",
        hash_version=2,
        tenant_id=str(row.tenant_id),
        resource_type=row.resource_type,
        resource_id=row.resource_id,
        outcome=row.outcome,
        detail=row.detail,
        occurred_at=row.occurred_at.isoformat(),
    )
    assert audit_service.hash_event(fields) != row.hash


@pytest.mark.parametrize("entry", ["scheduled", "immediate", "webhook"])
async def test_all_automation_entries_reject_disabled_model(
    db: AsyncSession, test_user: User, entry: str
) -> None:
    """定时、立即与Webhook均必须经过相同模型解析入口。"""
    import uuid
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import func, select

    from app.models.agent_run import AgentRun
    from app.models.assistant import Assistant
    from app.models.automation import (
        Automation,
        AutomationTrigger,
        AutomationTriggerType,
        WebhookEndpoint,
    )
    from app.models.model_config import ModelConfig
    from app.services import automation_service, webhook_service

    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="治理入口",
        default_model="deepseek-v4-flash",
    )
    db.add(assistant)
    await db.flush()
    automation = Automation(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        assistant=assistant,
        name="治理",
        goal="合成任务",
        timezone="UTC",
    )
    db.add(automation)
    await db.flush()
    db.add(ModelConfig(model_key="deepseek-v4-flash", enabled=False))
    now = datetime.now(UTC)
    db.add(
        AutomationTrigger(
            automation=automation,
            trigger_type=AutomationTriggerType.once,
            next_run_at=now - timedelta(seconds=1),
        )
    )
    await db.commit()
    if entry == "scheduled":
        assert await automation_service.claim_due_automations(now=now, db=db) == []
    elif entry == "immediate":
        with pytest.raises(automation_service.AutomationStateError, match="MODEL_DISABLED"):
            await automation_service.run_automation_now(automation.id, user_id=test_user.id, db=db)
    else:
        endpoint = WebhookEndpoint(id=uuid.uuid4(), automation_id=automation.id)
        with pytest.raises(webhook_service.AgentUnavailableError, match="MODEL_DISABLED"):
            await webhook_service._trigger_run(
                endpoint=endpoint,
                automation=automation,
                delivery_id="disabled",
                payload={},
                db=db,
                queue=None,
            )
    assert await db.scalar(select(func.count(AgentRun.id))) == 0


async def test_model_catalog_and_unknown_region_fallback_fail_closed(
    db: AsyncSession, test_user: User
) -> None:
    """目录遵守模型flag，未知回退区域不被冒认为local。"""
    from app.models.model_config import ModelConfig
    from app.services.governance import model_registry_service

    await flag_service.upsert_flag(db, "model.deepseek-v4-flash.disabled", enabled=True)
    await db.commit()
    assert "deepseek-v4-flash" not in {
        item["id"] for item in await model_registry_service.effective_models(db, test_user)
    }
    db.add(ModelConfig(model_key="deepseek-v4-flash", fallback_model_key="deepseek-v4-pro"))
    await db.commit()
    with pytest.raises(model_registry_service.ModelGovernanceError, match="MODEL_REGION_DENIED"):
        await model_registry_service.resolve_model(db, "deepseek-v4-flash", test_user)


async def test_history_price_and_cross_window_usage_are_stable(
    db: AsyncSession, test_user: User
) -> None:
    """旧Run恢复后的调用按当前窗口计量，价格快照不随改价变化。"""
    from datetime import UTC, datetime, timedelta

    from app.models.model_config import ModelPrice

    run = await _run_row(db, test_user, status=AgentRunStatus.queued)
    run.created_at = datetime.now(UTC) - timedelta(days=40)
    run.model_prices = {"input": 1.0, "output": 2.0}
    db.add(
        ModelPrice(
            model_key=run.model,
            prices={"input": 99.0, "output": 99.0},
            effective_from=datetime.now(UTC),
        )
    )
    await db.commit()
    await budget_service.reserve_model_call(
        db,
        test_user,
        run,
        input_bound=100,
        policy=None,
        max_tokens=10000,
        max_cost_cny=Decimal("1"),
    )
    await budget_service.settle_model_call(db, test_user, run, input_tokens=50, output_tokens=5)
    spend = await budget_service.window_spend(db, test_user.id, budget_service.default_day_start())
    assert spend.tokens == 55
    assert spend.cost_cny == Decimal("0.00006")


async def test_dynamic_pause_between_model_and_tool_prevents_execution(
    db: AsyncSession, test_user: User
) -> None:
    """运行中的暂停在下一工具安全边界生效。"""
    from sqlalchemy import func, select

    from app.models.tool_runtime import ToolExecution

    run = await _persisted_run(db, test_user)

    class PausingModel(_ModelScript):
        async def __call__(self, *args: object, **kwargs: object):
            test_user.agent_paused = True
            await db.commit()
            async for event in super().__call__(*args, **kwargs):
                yield event

    script = PausingModel([_tool_round()])
    result = await AgentCoordinator(model_stream=script, tool_registry=_web_search_registry()).run(
        run, db=db
    )
    assert result.status is AgentRunStatus.waiting_input
    assert result.error_message == "AGENT_PAUSED"
    assert await db.scalar(select(func.count(ToolExecution.id))) == 0


async def test_conservative_provider_budget_and_failed_usage_preserved(
    db: AsyncSession, test_user: User
) -> None:
    """调用带真实输出上限，失败前供应商已返回的使用量仍记账。"""
    from app.services.agent.coordinator import CoordinatorBudget
    from app.services.ai_service import ModelFailed, UsageDelta

    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 2.0}
    await db.commit()
    caps: list[int] = []

    async def stream(
        _model: str,
        _messages: list[dict[str, object]],
        _tools: list[dict[str, object]],
        *,
        enable_thinking: bool = False,
        max_output_tokens: int | None = None,
    ):
        assert max_output_tokens is not None
        caps.append(max_output_tokens)
        yield UsageDelta(input_tokens=100, output_tokens=10, total_tokens=110)
        yield ModelFailed(code="MODEL_TIMEOUT", message="合成超时")

    result = await AgentCoordinator(
        model_stream=stream,
        tool_registry=_web_search_registry(),
        budget=CoordinatorBudget(max_tokens=200000, max_cost_cny=Decimal("1")),
    ).run(run, db=db)
    assert result.status is AgentRunStatus.failed
    assert caps == [4096]
    assert run.input_tokens == 100 and run.output_tokens == 10
    assert run.estimated_cost_cny == Decimal("0.00012")
    assert run.reserved_tokens == 0


async def test_provider_without_usage_keeps_durable_reservation(
    db: AsyncSession, test_user: User
) -> None:
    """调用结束缺失使用量时停止恢复，不把未知费用当零。"""
    from app.services.agent.coordinator import CoordinatorBudget

    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    await db.commit()
    calls = 0

    async def stream(*args: object, **kwargs: object):
        nonlocal calls
        calls += 1
        yield ModelCompleted()

    coordinator = AgentCoordinator(
        model_stream=stream,
        tool_registry=_web_search_registry(),
        budget=CoordinatorBudget(max_tokens=200000, max_cost_cny=Decimal("1")),
    )
    result = await coordinator.run(run, db=db)
    assert result.status is AgentRunStatus.waiting_budget
    assert run.reserved_tokens > 0 and run.reserved_cost_cny > 0
    await db.commit()
    result = await coordinator.run(run, db=db)
    assert result.status is AgentRunStatus.waiting_budget and calls == 1


async def test_manual_tool_kill_cannot_be_bypassed_by_approval(
    db: AsyncSession, test_user: User
) -> None:
    """手动工具恢复持有审批也必须消费动态禁用。"""
    from app.services.tool_runtime_service import ToolRuntimeError, ToolRuntimeService

    service = ToolRuntimeService(_web_search_registry())
    execution = await service.create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="web_search",
        arguments={"query": "合成"},
        execution_location="cloud",
        db=db,
    )
    await db.commit()
    await flag_service.upsert_flag(db, "tool.web_search.disabled", enabled=True)
    await db.commit()
    with pytest.raises(ToolRuntimeError, match="TOOL_KILLED"):
        await service.execute(execution, arguments={"query": "合成"}, db=db, approved=True)


def test_network_domain_scope_rejects_nested_targets_and_unverifiable_search() -> None:
    """域名约束覆盖嵌套参数；无法约束的搜索入口不放行。"""
    from tests.unit.test_policy_service import _spec

    policy = policy_service.EffectivePolicy({"allowed_domains": ["allowed.example"]})
    assert policy_service.tool_decision(
        _spec(), policy, {"payload": {"url": "https://blocked.example/data"}}
    ) == (False, "DOMAIN_DENIED")
    assert policy_service.tool_decision(_spec(name="web_search"), policy, {"query": "x"}) == (
        False,
        "DOMAIN_SCOPE_UNVERIFIABLE",
    )


def test_redirect_target_consumes_scoped_domain_policy() -> None:
    """每一跳 URL 校验都消费同一调用域名白名单，先拒绝再解析地址。"""
    from app.services.tools.web_security import UrlPolicyError, resolve_public_url
    from app.tools.contracts import ALLOWED_TOOL_DOMAINS

    token = ALLOWED_TOOL_DOMAINS.set(["allowed.example"])
    try:
        with pytest.raises(UrlPolicyError, match="DOMAIN_DENIED"):
            resolve_public_url("https://blocked.example/redirect")
    finally:
        ALLOWED_TOOL_DOMAINS.reset(token)
