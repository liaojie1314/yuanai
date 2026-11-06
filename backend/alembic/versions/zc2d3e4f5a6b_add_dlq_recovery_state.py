"""保存死信对账与重试关联状态。

Revision ID: zc2d3e4f5a6b
Revises: zb1c2d3e4f5a
"""

import sqlalchemy as sa

from alembic import op

revision = "zc2d3e4f5a6b"
down_revision = "zb1c2d3e4f5a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """历史恢复失败进入待复核，不推断旧任务的副作用状态。"""
    op.add_column("agent_runs", sa.Column("dlq_note", sa.String(100), nullable=True))
    op.add_column(
        "agent_runs",
        sa.Column("recovery_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute(
        sa.text(
            "UPDATE agent_runs SET dlq_note = 'pending' "
            "WHERE status = 'failed' AND error_code = 'AGENT_REENQUEUE_EXCEEDED'"
        )
    )


def downgrade() -> None:
    """移除对账标记，保留原失败运行和审计历史。"""
    op.drop_column("agent_runs", "recovery_attempts")
    op.drop_column("agent_runs", "dlq_note")
