"""持久化用户数据任务与可执行的保留策略。

Revision ID: zd4e5f6a7b8c
Revises: zc2d3e4f5a6b
"""

import sqlalchemy as sa

from alembic import op

revision = "zd4e5f6a7b8c"
down_revision = "zc2d3e4f5a6b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """任务保留归属快照，账号删除后仍可验证完成回执。"""
    op.create_table(
        "data_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("operation", sa.String(16), nullable=False),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completed_items", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_items", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stage", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.String(100), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("receipt_hash", sa.String(64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "operation IN ('export', 'delete', 'purge_local')", name="ck_data_jobs_operation"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed')", name="ck_data_jobs_status"
        ),
        sa.CheckConstraint("progress BETWEEN 0 AND 100", name="ck_data_jobs_progress"),
    )
    op.create_index(
        "ix_data_jobs_owner_created", "data_jobs", ["tenant_id", "user_id", "created_at"]
    )
    op.create_index("ix_data_jobs_status_created", "data_jobs", ["status", "created_at"])
    op.create_table(
        "data_retentions",
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("conversations_days", sa.Integer(), nullable=True),
        sa.Column("screenshot_days", sa.Integer(), nullable=True),
        sa.Column("tool_log_days", sa.Integer(), nullable=True),
        sa.Column("artifact_days", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("last_swept_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(100), nullable=True),
        *[
            sa.CheckConstraint(
                f"{field} IS NULL OR {field} BETWEEN 1 AND 3650", name=f"ck_data_retentions_{field}"
            )
            for field in ("conversations_days", "screenshot_days", "tool_log_days", "artifact_days")
        ],
    )
    op.create_index("ix_data_retentions_tenant", "data_retentions", ["tenant_id"])


def downgrade() -> None:
    """移除数据任务与策略；业务数据、计费与审计保持原状。"""
    op.drop_table("data_retentions")
    op.drop_table("data_jobs")
