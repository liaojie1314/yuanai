"""保留模型调用的历史助理归属。

Revision ID: zb1c2d3e4f5a
Revises: za0b1c2d3e4f
"""

import sqlalchemy as sa

from alembic import op

revision = "zb1c2d3e4f5a"
down_revision = "za0b1c2d3e4f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """只回填仍有真实Run来源的助理ID，已丢失的历史归属保留未知。"""
    op.add_column("agent_model_calls", sa.Column("assistant_id", sa.Uuid(), nullable=True))
    op.execute(
        sa.text("""
        UPDATE agent_model_calls AS call SET assistant_id = run.assistant_id
        FROM agent_runs AS run WHERE call.run_id = run.id
    """)
    )
    op.create_index(
        "ix_agent_model_calls_assistant_created",
        "agent_model_calls",
        ["assistant_id", "created_at"],
    )


def downgrade() -> None:
    """移除助理拆分字段，不删除计费事实。"""
    op.drop_index("ix_agent_model_calls_assistant_created", table_name="agent_model_calls")
    op.drop_column("agent_model_calls", "assistant_id")
