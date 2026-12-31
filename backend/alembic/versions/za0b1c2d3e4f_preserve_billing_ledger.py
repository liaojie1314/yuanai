"""计费事实独立于可删除的业务对象。

Revision ID: za0b1c2d3e4f
Revises: z9f0a1b2c3d4
"""

import sqlalchemy as sa

from alembic import op

revision = "za0b1c2d3e4f"
down_revision = "z9f0a1b2c3d4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """固定账本归属并移除业务级联，保留旧Run已产生的汇总消费。"""
    op.add_column("agent_model_calls", sa.Column("model_key", sa.String(100), nullable=True))
    op.add_column("agent_model_calls", sa.Column("automation_id", sa.Uuid(), nullable=True))
    op.execute(
        sa.text("""
        UPDATE agent_model_calls AS call SET
            model_key = run.model,
            automation_id = (SELECT automation_id FROM automation_runs WHERE agent_run_id = run.id)
        FROM agent_runs AS run WHERE call.run_id = run.id
    """)
    )
    op.execute(
        sa.text("""
        INSERT INTO agent_model_calls
            (id, run_id, user_id, model_key, automation_id, tokens, cost_cny, settled, created_at)
        SELECT gen_random_uuid(), run.id, run.user_id, run.model,
            (SELECT automation_id FROM automation_runs WHERE agent_run_id = run.id),
            run.input_tokens + run.output_tokens + run.reserved_tokens,
            run.estimated_cost_cny + run.reserved_cost_cny,
            run.reserved_tokens = 0 AND run.reserved_cost_cny = 0, run.created_at
        FROM agent_runs AS run
        WHERE NOT EXISTS (SELECT 1 FROM agent_model_calls WHERE run_id = run.id)
            AND (run.input_tokens + run.output_tokens + run.reserved_tokens > 0
                OR run.estimated_cost_cny + run.reserved_cost_cny > 0)
    """)
    )
    op.alter_column("agent_model_calls", "model_key", nullable=False)
    for constraint in sa.inspect(op.get_bind()).get_foreign_keys("agent_model_calls"):
        if constraint["constrained_columns"] in (["run_id"], ["user_id"]):
            op.drop_constraint(constraint["name"], "agent_model_calls", type_="foreignkey")
    op.create_index(
        "ix_agent_model_calls_model_created", "agent_model_calls", ["model_key", "created_at"]
    )
    op.create_index(
        "ix_agent_model_calls_automation_created",
        "agent_model_calls",
        ["automation_id", "created_at"],
    )


def downgrade() -> None:
    """恢复业务引用；已存在孤立计费事实时数据库拒绝降级，不能静默删除。"""
    op.create_foreign_key(
        "agent_model_calls_run_id_fkey",
        "agent_model_calls",
        "agent_runs",
        ["run_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "agent_model_calls_user_id_fkey",
        "agent_model_calls",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_index("ix_agent_model_calls_automation_created", table_name="agent_model_calls")
    op.drop_index("ix_agent_model_calls_model_created", table_name="agent_model_calls")
    op.drop_column("agent_model_calls", "automation_id")
    op.drop_column("agent_model_calls", "model_key")
