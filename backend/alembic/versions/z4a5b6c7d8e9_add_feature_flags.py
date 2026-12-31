"""add feature flags and safety events

Revision ID: z4a5b6c7d8e9
Revises: z2e3f4a5b6c7

创建两张治理表：`feature_flags`（kill switch 与灰度发布的持久化开关）与
`safety_events`（治理面的安全事件信号）。两张表都不设 users/tenants 外键：
开关表的自洽标识（updated_by）与信号表的留痕需求（主体删除后事件仍在）
都不依赖引用完整性。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "z4a5b6c7d8e9"
down_revision: str | None = "z2e3f4a5b6c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """创建 feature_flags 与 safety_events 及其索引。"""

    op.create_table(
        "feature_flags",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("rollout_percent", sa.Integer(), nullable=True),
        sa.Column("tenant_ids", sa.JSON(), nullable=True),
        sa.Column("user_ids", sa.JSON(), nullable=True),
        sa.Column("client_versions", sa.JSON(), nullable=True),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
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
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "safety_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="info"),
        sa.Column("subject_type", sa.String(length=32), nullable=True),
        sa.Column("subject_id", sa.String(length=64), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_safety_events_tenant_id", "safety_events", ["tenant_id"])
    op.create_index("ix_safety_events_user_id", "safety_events", ["user_id"])
    op.create_index("ix_safety_events_created_at", "safety_events", ["created_at"])


def downgrade() -> None:
    """删除 safety_events 与 feature_flags。"""

    op.drop_index("ix_safety_events_created_at", table_name="safety_events")
    op.drop_index("ix_safety_events_user_id", table_name="safety_events")
    op.drop_index("ix_safety_events_tenant_id", table_name="safety_events")
    op.drop_table("safety_events")
    op.drop_table("feature_flags")
