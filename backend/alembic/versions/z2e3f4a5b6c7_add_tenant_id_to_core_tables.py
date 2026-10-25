"""核心业务表全量回填 tenant_id

Revision ID: z2e3f4a5b6c7
Revises: z1d2e3f4a5b6

给 18 张核心表加 `tenant_id`（Task 1 清单内的全部表）：加列 → 从 users（或经父表）
回填 → SET NOT NULL → 外键 → 索引。子表（messages、agent_steps、knowledge_documents、
knowledge_chunks、automation_triggers、agent_events、ingestion_jobs 等）不加冗余列，
隔离边界经父表外键派生（spec §4.3）。users.tenant_id 本轮保持可空，注册路径接线后
再收紧。列上不设 server_default：回填是一次性 UPDATE，新写入一律由应用层显式提供
租户，默认值会掩盖漏填的创建点。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "z2e3f4a5b6c7"
down_revision: str | None = "z1d2e3f4a5b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 直挂 user 列的表：(表名, 归属用户列)
_USER_OWNED_TABLES: tuple[tuple[str, str], ...] = (
    ("conversations", "user_id"),
    ("files", "user_id"),
    ("agent_runs", "user_id"),
    ("tool_executions", "user_id"),
    ("artifacts", "user_id"),
    ("approval_requests", "user_id"),
    ("memories", "user_id"),
    ("knowledge_bases", "owner_id"),
    ("skills", "user_id"),
    ("automations", "user_id"),
    ("automation_runs", "user_id"),
    ("assistants", "user_id"),
    ("persona_candidates", "user_id"),
    ("media_generation_tasks", "user_id"),
    ("execution_nodes", "user_id"),
)

# 经父表派生的表：(表名, 父表名, 指向父表的外键列)
_PARENT_DERIVED_TABLES: tuple[tuple[str, str, str], ...] = (
    ("knowledge_sources", "knowledge_bases", "knowledge_base_id"),
    ("webhook_endpoints", "automations", "automation_id"),
    ("assistant_personas", "assistants", "assistant_id"),
)


def upgrade() -> None:
    """加列、按用户或父表回填租户，再收紧为 NOT NULL 并建外键与索引。"""

    for table, _user_column in _USER_OWNED_TABLES:
        op.add_column(table, sa.Column("tenant_id", sa.Uuid(), nullable=True))
    for table, _parent_table, _parent_column in _PARENT_DERIVED_TABLES:
        op.add_column(table, sa.Column("tenant_id", sa.Uuid(), nullable=True))

    for table, user_column in _USER_OWNED_TABLES:
        op.execute(
            f"UPDATE {table} SET tenant_id = users.tenant_id "
            f"FROM users WHERE {table}.{user_column} = users.id "
            f"AND {table}.tenant_id IS NULL AND users.tenant_id IS NOT NULL"
        )
    for table, parent_table, parent_column in _PARENT_DERIVED_TABLES:
        op.execute(
            f"UPDATE {table} SET tenant_id = parent.tenant_id "
            f"FROM {parent_table} AS parent WHERE {table}.{parent_column} = parent.id "
            f"AND {table}.tenant_id IS NULL AND parent.tenant_id IS NOT NULL"
        )

    for table, _user_column in _USER_OWNED_TABLES:
        op.alter_column(table, "tenant_id", nullable=False)
        op.create_foreign_key(
            f"fk_{table}_tenant_id", table, "tenants", ["tenant_id"], ["id"]
        )
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
    for table, _parent_table, _parent_column in _PARENT_DERIVED_TABLES:
        op.alter_column(table, "tenant_id", nullable=False)
        op.create_foreign_key(
            f"fk_{table}_tenant_id", table, "tenants", ["tenant_id"], ["id"]
        )
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])


def downgrade() -> None:
    """撤销全部 tenant_id 列及其索引与外键。

    租户归属关系随列删除一并丢失，这是回退的既定代价。
    """

    for table, _parent_table, _parent_column in _PARENT_DERIVED_TABLES:
        op.drop_index(f"ix_{table}_tenant_id", table_name=table)
        op.drop_constraint(f"fk_{table}_tenant_id", table, type_="foreignkey")
        op.drop_column(table, "tenant_id")
    for table, _user_column in _USER_OWNED_TABLES:
        op.drop_index(f"ix_{table}_tenant_id", table_name=table)
        op.drop_constraint(f"fk_{table}_tenant_id", table, type_="foreignkey")
        op.drop_column(table, "tenant_id")
