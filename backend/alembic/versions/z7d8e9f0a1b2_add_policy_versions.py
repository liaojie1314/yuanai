"""add policy versions and data classification columns

Revision ID: z7d8e9f0a1b2
Revises: z6c7d8e9f0a1

策略版本化 + 数据分级声明（phase-8 §6/§10）：`policy_versions` 表、
`tool_executions.policy_version_id`（每次执行记录生效策略版本）、
`agent_runs.policy_version_ids`（Run 启动时钉住各层版本）、
`knowledge_sources` / `mcp_servers` 的 `max_data_classification` 声明列。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "z7d8e9f0a1b2"
down_revision: str | None = "z6c7d8e9f0a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """建策略表并补执行记录与分级声明列。"""

    op.create_table(
        "policy_versions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("assistant_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("rules", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "scope",
            "tenant_id",
            "user_id",
            "assistant_id",
            "version",
            name="uq_policy_versions_scope_version",
        ),
    )
    op.create_index(
        "ix_policy_versions_lookup",
        "policy_versions",
        ["scope", "tenant_id", "user_id", "assistant_id"],
    )
    op.add_column(
        "tool_executions",
        sa.Column("policy_version_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "agent_runs",
        sa.Column("policy_version_ids", sa.JSON(), nullable=True),
    )
    op.add_column(
        "knowledge_sources",
        sa.Column(
            "max_data_classification",
            sa.String(length=16),
            nullable=False,
            server_default="sensitive",
        ),
    )
    op.add_column(
        "mcp_servers",
        sa.Column(
            "max_data_classification",
            sa.String(length=16),
            nullable=False,
            server_default="personal",
        ),
    )


def downgrade() -> None:
    """撤销策略面与分级列。"""

    op.drop_column("mcp_servers", "max_data_classification")
    op.drop_column("knowledge_sources", "max_data_classification")
    op.drop_column("agent_runs", "policy_version_ids")
    op.drop_column("tool_executions", "policy_version_id")
    op.drop_index("ix_policy_versions_lookup", table_name="policy_versions")
    op.drop_table("policy_versions")
