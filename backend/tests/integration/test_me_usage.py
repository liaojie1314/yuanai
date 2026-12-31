"""用户用量与预算的账本精度、所有权和实际预算闸合同。"""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentModelCall, AgentRun, AgentRunStatus
from app.models.assistant import Assistant
from app.models.audit import AuditEvent
from app.models.automation import (
    Automation,
    AutomationStatus,
    AutomationTrigger,
    AutomationTriggerType,
)
from app.models.budget import UserBudget
from app.models.file import File
from app.models.user import User
from app.services.governance import budget_service


async def test_empty_usage_and_budget_defaults(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """未配置上限返回明确空值；用量金额以十进制字符串传递。"""
    response = await client.get("/api/v1/me/usage", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert (
        data["tokens"] == data["reservedTokens"] == data["toolCalls"] == data["storageBytes"] == 0
    )
    assert Decimal(data["costCny"]) == Decimal(data["reservedCostCny"]) == 0
    assert isinstance(data["costCny"], str)
    assert data["breakdown"] == [] and data["breakdownTotal"] == 0
    assert data["timezone"] == "UTC"
    budgets = await client.get("/api/v1/me/budgets", headers=auth_headers)
    assert budgets.status_code == 200
    assert budgets.json() == {
        "monthlyTokenLimit": None,
        "monthlyCostCnyLimit": None,
        "dailyCostCnyLimit": None,
        "softWarnPercent": 80,
    }
    assert (await client.get("/api/v1/me/usage")).status_code in (401, 403)
    assert (
        await client.get("/api/v1/me/usage?group_by=user", headers=auth_headers)
    ).status_code == 422


async def test_usage_keeps_deleted_run_costs_and_excludes_other_owners(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    auth_headers: dict[str, str],
) -> None:
    """历史费用不依赖存活 Run，预留单列且不能混入其他账户的费用和文件。"""
    now = datetime.now(UTC)
    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="历史合成助理",
        default_model="synthetic",
    )
    db.add(assistant)
    await db.flush()
    run = AgentRun(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        assistant_id=assistant.id,
        goal="private-goal",
        model="synthetic",
        status=AgentRunStatus.succeeded,
        estimated_cost_cny=99,
    )
    db.add(run)
    await db.flush()
    for owner, model, cost, settled, created in (
        (test_user, "precise-model", "0.123456789", True, now),
        (test_user, "reserved-model", "0.25", False, now),
        (operator_user, "private-other-model", "99", True, now),
        (
            test_user,
            "last-month-model",
            "8",
            True,
            now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(seconds=1),
        ),
    ):
        db.add(
            AgentModelCall(
                run_id=run.id if owner.id == test_user.id else uuid.uuid4(),
                user_id=owner.id,
                assistant_id=assistant.id if owner.id == test_user.id else None,
                model_key=model,
                tokens=120,
                cost_cny=Decimal(cost),
                settled=settled,
                created_at=created,
            )
        )
    for owner, size in ((test_user, 123), (operator_user, 999)):
        db.add(
            File(
                user_id=owner.id,
                tenant_id=owner.tenant_id,
                filename="private-file.txt",
                mime_type="text/plain",
                size_bytes=size,
                s3_key=f"private/{owner.id}",
            )
        )
    await db.commit()
    await db.delete(run)
    await db.commit()
    for period in ("today", "month"):
        response = await client.get(
            "/api/v1/me/usage",
            headers=auth_headers,
            params={"period": period, "group_by": "model", "limit": 1},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["costCny"] == "0.123456789"
        assert Decimal(data["reservedCostCny"]) == Decimal("0.25")
        assert data["tokens"] == data["reservedTokens"] == 120
        assert data["runs"] == 0 and data["storageBytes"] == 123
        assert data["breakdownTotal"] == 1
        assert data["breakdown"][0]["key"] == "precise-model"
        assert data["breakdown"][0]["costCny"] == data["costCny"]
        assert "private" not in response.text and "last-month" not in response.text
    response = await client.get(
        "/api/v1/me/usage", headers=auth_headers, params={"group_by": "assistant"}
    )
    assert response.json()["breakdown"][0]["label"] == "历史合成助理"


async def test_budget_zero_null_and_partial_updates_reach_runtime(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_user: User,
    auth_headers: dict[str, str],
) -> None:
    """零上限确实拦截，null清空且局部保存不重置其他字段或其他用户。"""
    db.add(UserBudget(user_id=str(operator_user.id), monthly_cost_cny_limit=Decimal("50")))
    await db.commit()
    result = await client.put(
        "/api/v1/me/budgets",
        headers=auth_headers,
        json={"monthlyTokenLimit": 0, "dailyCostCnyLimit": "1.2500", "softWarnPercent": 75},
    )
    assert result.status_code == 200
    assert result.json()["monthlyTokenLimit"] == 0
    assert Decimal(result.json()["dailyCostCnyLimit"]) == Decimal("1.25")
    with pytest.raises(budget_service.BudgetExceededError) as stopped:
        await budget_service.check_budget_gate(db, test_user, emit_events=False)
    assert stopped.value.scope == "monthly_tokens"
    await db.commit()
    result = await client.put(
        "/api/v1/me/budgets", headers=auth_headers, json={"monthlyTokenLimit": None}
    )
    assert result.status_code == 200
    assert result.json()["monthlyTokenLimit"] is None
    assert Decimal(result.json()["dailyCostCnyLimit"]) == Decimal("1.25")
    assert result.json()["softWarnPercent"] == 75
    await budget_service.check_budget_gate(db, test_user, emit_events=False)
    await db.commit()
    other = await db.get(UserBudget, str(operator_user.id))
    assert other is not None and other.monthly_cost_cny_limit == Decimal("50")
    events = (
        await db.scalars(select(AuditEvent).where(AuditEvent.action == "budget.update"))
    ).all()
    assert len(events) == 2 and all(e.actor_user_id == test_user.id for e in events)


async def test_budget_rejects_unrepresentable_or_invalid_inputs(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    """数据库精度边界、非有限数、布尔值与未知字段不能悄悄截断或放过。"""
    for patch in (
        {"monthlyTokenLimit": -1},
        {"monthlyTokenLimit": True},
        {"monthlyTokenLimit": 2147483648},
        {"dailyCostCnyLimit": "NaN"},
        {"dailyCostCnyLimit": "Infinity"},
        {"dailyCostCnyLimit": "-0.1"},
        {"dailyCostCnyLimit": "0.00001"},
        {"dailyCostCnyLimit": "100000000"},
        {"softWarnPercent": 0},
        {"softWarnPercent": 101},
        {"softWarnPercent": None},
        {"userId": str(uuid.uuid4())},
    ):
        assert (
            await client.put("/api/v1/me/budgets", headers=auth_headers, json=patch)
        ).status_code == 422


async def test_automation_budget_patch_is_exact_scoped_and_consumed(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    auth_headers: dict[str, str],
    operator_auth_headers: dict[str, str],
) -> None:
    """自动化三种预算可以保存及清空，单次零上限参与现有预算交集。"""
    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="预算合成助理",
        default_model="synthetic",
    )
    db.add(assistant)
    await db.flush()
    automation = Automation(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        assistant_id=assistant.id,
        name="预算自动化",
        goal="private-goal",
        timezone="UTC",
        status=AutomationStatus.paused,
    )
    db.add(automation)
    await db.flush()
    db.add(
        AutomationTrigger(
            automation_id=automation.id,
            trigger_type=AutomationTriggerType.once,
            scheduled_at=datetime.now(UTC) + timedelta(days=1),
            next_run_at=datetime.now(UTC) + timedelta(days=1),
        )
    )
    await db.commit()
    url = f"/api/v1/automations/{automation.id}"
    response = await client.patch(
        url,
        headers=auth_headers,
        json={"budgetPerRunCny": "0", "budgetDailyCny": "1.2300", "budgetMonthlyCny": "20.4500"},
    )
    assert response.status_code == 200
    assert Decimal(response.json()["budgetPerRunCny"]) == 0
    assert Decimal(response.json()["budgetDailyCny"]) == Decimal("1.23")
    await db.refresh(automation)
    _, cost, _ = await budget_service.effective_budgets(db, test_user, automation)
    assert cost == 0
    await db.commit()
    response = await client.patch(url, headers=auth_headers, json={"budgetPerRunCny": None})
    assert response.status_code == 200 and response.json()["budgetPerRunCny"] is None
    assert Decimal(response.json()["budgetMonthlyCny"]) == Decimal("20.45")
    assert (
        await client.patch(url, headers=operator_auth_headers, json={"budgetDailyCny": "99"})
    ).status_code == 404
    assert (
        await client.patch(url, headers=auth_headers, json={"budgetDailyCny": "-1"})
    ).status_code == 422
