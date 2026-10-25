"""add user budgets and cny cost column

Revision ID: z6c7d8e9f0a1
Revises: z5b6c7d8e9f0

预算与成本核算（phase-8 §3.3 / §5.2）：`user_budgets` 表、
`agent_runs.estimated_cost_cny`（成本唯一真源，CNY）、automations 三条独立预算列。
waiting_budget 是非原生枚举值，无需 DDL（status 列为 varchar 存储）。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "z6c7d8e9f0a1"
down_revision: str | None = "z5b6c7d8e9f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """建预算表并加成本列。"""

    op.create_table(
        "user_budgets",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("monthly_token_limit", sa.Integer(), nullable=True),
        sa.Column("monthly_cost_cny_limit", sa.Numeric(12, 4), nullable=True),
        sa.Column("daily_cost_cny_limit", sa.Numeric(12, 4), nullable=True),
        sa.Column("soft_warn_percent", sa.Integer(), nullable=False, server_default="80"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.add_column(
        "agent_runs",
        sa.Column("estimated_cost_cny", sa.Numeric(12, 6), nullable=False, server_default="0"),
    )
    op.add_column(
        "automations",
        sa.Column("budget_per_run_cny", sa.Numeric(12, 4), nullable=True),
    )
    op.add_column(
        "automations",
        sa.Column("budget_daily_cny", sa.Numeric(12, 4), nullable=True),
    )
    op.add_column(
        "automations",
        sa.Column("budget_monthly_cny", sa.Numeric(12, 4), nullable=True),
    )


def downgrade() -> None:
    """撤销预算面。"""

    op.drop_column("automations", "budget_monthly_cny")
    op.drop_column("automations", "budget_daily_cny")
    op.drop_column("automations", "budget_per_run_cny")
    op.drop_column("agent_runs", "estimated_cost_cny")
    op.drop_table("user_budgets")
