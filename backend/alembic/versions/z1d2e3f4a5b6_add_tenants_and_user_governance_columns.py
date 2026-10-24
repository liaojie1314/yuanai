"""多租户地基：tenants 表与 users 治理列

Revision ID: z1d2e3f4a5b6
Revises: y0d1e2f3a4b5

建 `tenants`（个人租户，namespace 全局唯一不可猜测）；users 加 role / tenant_id /
is_active / mfa_enabled / mfa_secret_ref / agent_paused 六列；并对每个存量用户
建 personal 租户后回填 `users.tenant_id`，保证回填后无任何用户悬空。
"""

import secrets
import uuid
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "z1d2e3f4a5b6"
down_revision: str | None = "y0d1e2f3a4b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def backfill_personal_tenants(conn: sa.Connection) -> None:
    """为每个尚未绑定租户的存量用户建 personal 租户并回填 users.tenant_id。

    幂等：只处理 `tenant_id IS NULL` 的行；namespace 用 secrets.token_hex(16)
    生成，靠 tenants.namespace 的唯一约束兜底；同步连接版实现，
    迁移与测试（AsyncSession.run_sync）共用同一段逻辑。
    """

    rows = conn.execute(
        sa.text("SELECT id, username FROM users WHERE tenant_id IS NULL")
    ).all()
    for user_id, username in rows:
        tenant_id = uuid.uuid4()
        conn.execute(
            sa.text(
                "INSERT INTO tenants (id, name, namespace, kind) "
                "VALUES (:id, :name, :namespace, :kind)"
            ),
            {
                "id": tenant_id,
                "name": f"personal:{username}",
                "namespace": secrets.token_hex(16),
                "kind": "personal",
            },
        )
        conn.execute(
            sa.text("UPDATE users SET tenant_id = :tenant_id WHERE id = :user_id"),
            {"tenant_id": tenant_id, "user_id": user_id},
        )


def upgrade() -> None:
    """落地 tenants 表、users 治理列，并把存量用户全部绑到各自的 personal 租户。"""

    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("namespace", sa.String(length=32), nullable=False),
        sa.Column(
            "kind", sa.String(length=16), nullable=False, server_default=sa.text("'personal'")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("namespace", name="uq_tenants_namespace"),
    )

    op.add_column(
        "users",
        sa.Column("role", sa.String(length=32), nullable=False, server_default=sa.text("'user'")),
    )
    op.add_column("users", sa.Column("tenant_id", sa.Uuid(), nullable=True))
    op.add_column(
        "users",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "users",
        sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("users", sa.Column("mfa_secret_ref", sa.String(length=255), nullable=True))
    op.add_column(
        "users",
        sa.Column("agent_paused", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_foreign_key("fk_users_tenant_id", "users", "tenants", ["tenant_id"], ["id"])
    op.create_index("ix_users_tenant_id", "users", ["tenant_id"])

    backfill_personal_tenants(op.get_bind())


def downgrade() -> None:
    """撤回 users 治理列并删除 tenants 表。

    role 列的运营赋值与租户绑定关系随列删除一并丢失，这是回退的既定代价。
    """

    op.drop_index("ix_users_tenant_id", table_name="users")
    op.drop_constraint("fk_users_tenant_id", "users", type_="foreignkey")
    op.drop_column("users", "agent_paused")
    op.drop_column("users", "mfa_secret_ref")
    op.drop_column("users", "mfa_enabled")
    op.drop_column("users", "is_active")
    op.drop_column("users", "tenant_id")
    op.drop_column("users", "role")
    op.drop_table("tenants")
