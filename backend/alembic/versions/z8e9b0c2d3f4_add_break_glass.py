"""add break glass requests

Revision ID: z8e9b0c2d3f4
Revises: z8a9b0c1d2e3

break-glass 紧急访问窗口与用户主动诊断授权共用的请求表。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "z8e9b0c2d3f4"
down_revision: str | None = "z8a9b0c1d2e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """建 break_glass_requests 表与查询索引。"""

    op.create_table(
        "break_glass_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "target_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "requested_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("ticket", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column(
            "approved_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mfa_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_break_glass_requests_target_status",
        "break_glass_requests",
        ["target_user_id", "status"],
    )
    op.create_index(
        "ix_break_glass_requests_target_run",
        "break_glass_requests",
        ["target_user_id", "run_id"],
    )
    op.create_index(
        "ix_break_glass_requests_target_user_id", "break_glass_requests", ["target_user_id"]
    )
    op.create_index("ix_break_glass_requests_run_id", "break_glass_requests", ["run_id"])
    op.create_index("ix_break_glass_requests_status", "break_glass_requests", ["status"])


def downgrade() -> None:
    """删回 break_glass_requests 表。"""

    op.drop_index("ix_break_glass_requests_status", table_name="break_glass_requests")
    op.drop_index("ix_break_glass_requests_run_id", table_name="break_glass_requests")
    op.drop_index(
        "ix_break_glass_requests_target_user_id", table_name="break_glass_requests"
    )
    op.drop_index("ix_break_glass_requests_target_run", table_name="break_glass_requests")
    op.drop_index(
        "ix_break_glass_requests_target_status", table_name="break_glass_requests"
    )
    op.drop_table("break_glass_requests")
