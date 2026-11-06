"""业务对象删除不能删除已发生的费用或未确认预留。"""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun
from app.models.assistant import Assistant
from app.models.automation import Automation, AutomationRun
from app.models.model_config import ModelConfig
from app.models.user import User
from app.services.governance import budget_service
from app.services.governance.tenant_service import ensure_personal_tenant
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_kill_switch import _persisted_run


@pytest.mark.parametrize("settled", [False, True])
async def test_delete_assistant_preserves_cost_and_reservation(
    db: AsyncSession, test_user: User, settled: bool
) -> None:
    """删除助理级联删除Run后，账本里的消费或预留仍在用户窗口内。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    await db.commit()
    await budget_service.reserve_model_call(
        db,
        test_user,
        run,
        input_bound=100,
        policy=None,
        max_tokens=200000,
        max_cost_cny=Decimal("1"),
    )
    if settled:
        await budget_service.settle_model_call(
            db, test_user, run, input_tokens=100, output_tokens=10
        )
    before = await budget_service.window_spend(db, test_user.id, budget_service.default_day_start())
    await db.execute(delete(Assistant).where(Assistant.id == run.assistant_id))
    await db.commit()
    after = await budget_service.window_spend(db, test_user.id, budget_service.default_day_start())
    assert after == before
    assert after.tokens > 0 and after.cost_cny > 0


async def test_deleted_run_still_uses_global_model_daily_quota(
    db: AsyncSession, test_user: User
) -> None:
    """删除一个用户的业务数据不能给另一个用户重新放出模型日额度。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    model_config = await db.get(ModelConfig, run.model)
    assert model_config is not None
    model_config.daily_token_limit = 4196
    await db.commit()
    await budget_service.reserve_model_call(
        db,
        test_user,
        run,
        input_bound=100,
        policy=None,
        max_tokens=200000,
        max_cost_cny=Decimal("1"),
    )
    await db.execute(delete(Assistant).where(Assistant.id == run.assistant_id))
    await db.commit()
    other = User(
        id=uuid.uuid4(),
        email="ledger-other@example.com",
        username="ledger-other",
        hashed_password="unused",
    )
    await ensure_personal_tenant(db, other)
    db.add(other)
    await db.commit()
    next_run = await _persisted_run(db, other)
    next_run.model_prices = {"input": 1.0, "output": 1.0}
    await db.commit()
    with pytest.raises(budget_service.BudgetExceededError, match="model_call"):
        await budget_service.reserve_model_call(
            db,
            other,
            next_run,
            input_bound=1,
            policy=None,
            max_tokens=200000,
            max_cost_cny=Decimal("1"),
        )


async def test_automation_ownership_survives_deleted_run(db: AsyncSession, test_user: User) -> None:
    """自动化账本归属不依赖仍存在的AutomationRun内连接。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    automation = Automation(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        assistant_id=run.assistant_id,
        name="账本保留",
        goal="合成任务",
        timezone="UTC",
    )
    db.add(automation)
    await db.flush()
    from datetime import UTC, datetime

    db.add(
        AutomationRun(
            automation_id=automation.id,
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            agent_run_id=run.id,
            occurrence_key="ledger",
            scheduled_for=datetime.now(UTC),
        )
    )
    await db.commit()
    await budget_service.reserve_model_call(
        db,
        test_user,
        run,
        input_bound=100,
        policy=None,
        max_tokens=200000,
        max_cost_cny=Decimal("1"),
    )
    before = await budget_service._automation_spend(
        db, automation.id, budget_service.default_day_start()
    )
    await db.execute(delete(AgentRun).where(AgentRun.id == run.id))
    await db.commit()
    assert before > 0
    assert (
        await budget_service._automation_spend(
            db, automation.id, budget_service.default_day_start()
        )
        == before
    )


async def test_ledger_migration_backfills_and_removes_cascade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """在隔离PostgreSQL schema执行真实迁移，验证旧账本/旧汇总和删除保留。"""
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import text

    from tests.conftest import TestSessionLocal

    path = Path(__file__).parents[2] / "alembic/versions/za0b1c2d3e4f_preserve_billing_ledger.py"
    spec = importlib.util.spec_from_file_location("ledger_retention_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    schema = "ledger_probe_" + uuid.uuid4().hex
    user_id, run_id, legacy_id, automation_id = [uuid.uuid4() for _ in range(4)]
    async with TestSessionLocal() as session:
        await session.execute(text(f'CREATE SCHEMA "{schema}"'))
        await session.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        await session.execute(text("CREATE TABLE users (id uuid PRIMARY KEY)"))
        await session.execute(
            text(
                "CREATE TABLE agent_runs (id uuid PRIMARY KEY, user_id uuid REFERENCES "
                "users ON DELETE CASCADE, model varchar(100), input_tokens integer, "
                "output_tokens integer, reserved_tokens integer, estimated_cost_cny "
                "numeric(12,6), reserved_cost_cny numeric(18,9), created_at "
                "timestamptz DEFAULT now())"
            )
        )
        await session.execute(
            text(
                "CREATE TABLE automation_runs (agent_run_id uuid UNIQUE REFERENCES "
                "agent_runs ON DELETE SET NULL, automation_id uuid)"
            )
        )
        await session.execute(
            text(
                "CREATE TABLE agent_model_calls (id uuid PRIMARY KEY, run_id uuid NOT "
                "NULL REFERENCES agent_runs ON DELETE CASCADE, user_id uuid NOT NULL "
                "REFERENCES users ON DELETE CASCADE, tokens integer, cost_cny "
                "numeric(18,9), settled boolean, created_at timestamptz DEFAULT now())"
            )
        )
        await session.execute(text("INSERT INTO users VALUES (:id)"), {"id": user_id})
        for ident, spent, reserved in (
            (run_id, Decimal("0"), Decimal("0.5")),
            (legacy_id, Decimal("0.2"), Decimal("0")),
        ):
            await session.execute(
                text(
                    "INSERT INTO "
                    "agent_runs(id,user_id,model,input_tokens,output_tokens,"
                    "reserved_tokens,estimated_cost_cny,reserved_cost_cny) "
                    "VALUES (:id,:user,'synthetic-model',100,0,0,:spent,:reserved)"
                ),
                {"id": ident, "user": user_id, "spent": spent, "reserved": reserved},
            )
        await session.execute(
            text("INSERT INTO automation_runs VALUES (:run,:automation)"),
            {"run": run_id, "automation": automation_id},
        )
        await session.execute(
            text(
                "INSERT INTO "
                "agent_model_calls(id,run_id,user_id,tokens,cost_cny,settled) VALUES "
                "(:id,:run,:user,500,0.5,false)"
            ),
            {"id": uuid.uuid4(), "run": run_id, "user": user_id},
        )
        connection = await session.connection()

        def upgrade(sync_connection):
            monkeypatch.setattr(
                migration, "op", Operations(MigrationContext.configure(sync_connection))
            )
            migration.upgrade()

        await connection.run_sync(upgrade)
        rows = (
            await session.execute(
                text(
                    "SELECT model_key,automation_id,cost_cny,settled FROM "
                    "agent_model_calls ORDER BY cost_cny"
                )
            )
        ).all()
        assert rows == [
            ("synthetic-model", None, Decimal("0.2"), True),
            ("synthetic-model", automation_id, Decimal("0.5"), False),
        ]
        # 对追加迁移同时验证可回填记录和已无业务Run的历史记录。
        assistant_id, orphan_run_id = uuid.uuid4(), uuid.uuid4()
        await session.execute(text("ALTER TABLE agent_runs ADD COLUMN assistant_id uuid"))
        await session.execute(
            text("UPDATE agent_runs SET assistant_id=:assistant"), {"assistant": assistant_id}
        )
        await session.execute(
            text(
                "INSERT INTO agent_model_calls(id,run_id,user_id,model_key,tokens,"
                "cost_cny,settled) "
                "VALUES (:id,:run,:user,'synthetic-model',0,0,true)"
            ),
            {"id": uuid.uuid4(), "run": orphan_run_id, "user": user_id},
        )
        next_path = path.with_name("zb1c2d3e4f5a_snapshot_billing_assistant.py")
        next_spec = importlib.util.spec_from_file_location("billing_assistant_migration", next_path)
        assert next_spec is not None and next_spec.loader is not None
        next_migration = importlib.util.module_from_spec(next_spec)
        next_spec.loader.exec_module(next_migration)

        def upgrade_assistant(sync_connection):
            monkeypatch.setattr(
                next_migration, "op", Operations(MigrationContext.configure(sync_connection))
            )
            next_migration.upgrade()

        await connection.run_sync(upgrade_assistant)
        assert (
            await session.scalar(
                text("SELECT assistant_id FROM agent_model_calls WHERE run_id=:run"),
                {"run": run_id},
            )
            == assistant_id
        )
        assert (
            await session.scalar(
                text("SELECT assistant_id FROM agent_model_calls WHERE run_id=:run"),
                {"run": orphan_run_id},
            )
            is None
        )
        await session.execute(text("DELETE FROM users"))
        assert await session.scalar(text("SELECT count(*) FROM agent_runs")) == 0
        assert await session.scalar(text("SELECT sum(cost_cny) FROM agent_model_calls")) == Decimal(
            "0.7"
        )
        await session.rollback()


async def test_deleted_assistant_keeps_billing_attribution(
    db: AsyncSession, test_user: User
) -> None:
    """历史助理维度取账本快照，不能因业务助理删除变成无归属。"""
    from sqlalchemy import select

    from app.models.agent_run import AgentModelCall

    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    assistant_id = run.assistant_id
    await db.commit()
    await budget_service.reserve_model_call(
        db,
        test_user,
        run,
        input_bound=100,
        policy=None,
        max_tokens=200000,
        max_cost_cny=Decimal("1"),
    )
    await db.execute(delete(Assistant).where(Assistant.id == assistant_id))
    await db.commit()
    call = await db.scalar(select(AgentModelCall).where(AgentModelCall.run_id == run.id))
    assert call is not None
    assert getattr(call, "assistant_id", None) == assistant_id
