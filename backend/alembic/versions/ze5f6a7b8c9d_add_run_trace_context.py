"""保留跨审批和恢复片段所需的最小 W3C traceparent。

Revision ID: ze5f6a7b8c9d
Revises: zd4e5f6a7b8c
"""

import sqlalchemy as sa

from alembic import op

revision = "ze5f6a7b8c9d"
down_revision = "zd4e5f6a7b8c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """仅增加服务端可空上下文；不回填、不复制任何业务正文。"""
    op.add_column("agent_runs", sa.Column("trace_context", sa.String(55), nullable=True))


def downgrade() -> None:
    """移除诊断上下文列，不影响 Run 业务状态。"""
    op.drop_column("agent_runs", "trace_context")
