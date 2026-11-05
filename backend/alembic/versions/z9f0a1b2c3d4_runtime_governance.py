"""保存运行策略、价格与跨进程预算预留。

Revision ID: z9f0a1b2c3d4
Revises: z8e9b0c2d3f4
"""

import sqlalchemy as sa

from alembic import op

revision = "z9f0a1b2c3d4"
down_revision = "z8e9b0c2d3f4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """添加可恢复的治理运行状态。"""
    op.create_table(
        "agent_model_calls",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "run_id", sa.Uuid(), sa.ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("tokens", sa.Integer(), nullable=False),
        sa.Column("cost_cny", sa.Numeric(18, 9), nullable=False),
        sa.Column("settled", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    for column in ("run_id", "user_id", "created_at"):
        op.create_index(f"ix_agent_model_calls_{column}", "agent_model_calls", [column])
    op.add_column(
        "audit_events", sa.Column("hash_version", sa.Integer(), nullable=False, server_default="1")
    )
    op.add_column("agent_runs", sa.Column("model_route_reason", sa.String(255), nullable=True))
    op.add_column("agent_runs", sa.Column("model_prices", sa.JSON(), nullable=True))
    op.add_column(
        "agent_runs", sa.Column("reserved_tokens", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "agent_runs",
        sa.Column("reserved_cost_cny", sa.Numeric(18, 9), nullable=False, server_default="0"),
    )
    op.add_column("tool_executions", sa.Column("policy_version_ids", sa.JSON(), nullable=True))
    op.add_column("model_configs", sa.Column("data_region", sa.String(64), nullable=True))


def downgrade() -> None:
    """移除运行治理状态列。"""
    op.drop_table("agent_model_calls")
    op.drop_column("audit_events", "hash_version")
    op.drop_column("model_configs", "data_region")
    op.drop_column("tool_executions", "policy_version_ids")
    for column in ("reserved_cost_cny", "reserved_tokens", "model_prices", "model_route_reason"):
        op.drop_column("agent_runs", column)
