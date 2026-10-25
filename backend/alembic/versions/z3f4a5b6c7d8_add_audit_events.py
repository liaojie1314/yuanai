"""add audit events hash chain

Revision ID: z3f4a5b6c7d8
Revises: z4a5b6c7d8e9

创建 append-only 的 `audit_events` 表与拒绝 UPDATE/DELETE 的数据库触发器
（phase-8 §7.2 哈希链深度）；同时把 `users.tenant_id` 收紧为 NOT NULL
（T1/T3 已完成全量回填与四条建用户路径接线）。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "z3f4a5b6c7d8"
down_revision: str | None = "z4a5b6c7d8e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TRIGGER_FUNCTION = """
CREATE OR REPLACE FUNCTION audit_events_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only';
END;
$$ LANGUAGE plpgsql;
"""

_DROP_TRIGGER = "DROP TRIGGER IF EXISTS audit_events_immutable ON audit_events"
_DROP_FUNCTION = "DROP FUNCTION IF EXISTS audit_events_immutable()"


def upgrade() -> None:
    """建表、索引、不可变触发器，并收紧 users.tenant_id。"""

    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("actor_role", sa.String(length=32), nullable=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("resource_id", sa.String(length=64), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=False, server_default="success"),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("hash", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_events_action", "audit_events", ["action"])
    op.create_index("ix_audit_events_actor", "audit_events", ["actor_user_id"])
    op.create_index("ix_audit_events_occurred_at", "audit_events", ["occurred_at"])
    op.execute(_TRIGGER_FUNCTION)
    op.execute(
        "CREATE TRIGGER audit_events_immutable BEFORE UPDATE OR DELETE ON audit_events "
        "FOR EACH ROW EXECUTE FUNCTION audit_events_immutable()"
    )
    op.alter_column("users", "tenant_id", existing_type=sa.Uuid(), nullable=False)


def downgrade() -> None:
    """撤销触发器与表；users.tenant_id 放回可空。"""

    op.alter_column("users", "tenant_id", existing_type=sa.Uuid(), nullable=True)
    op.execute(_DROP_TRIGGER)
    op.execute(_DROP_FUNCTION)
    op.drop_index("ix_audit_events_occurred_at", table_name="audit_events")
    op.drop_index("ix_audit_events_actor", table_name="audit_events")
    op.drop_index("ix_audit_events_action", table_name="audit_events")
    op.drop_table("audit_events")
