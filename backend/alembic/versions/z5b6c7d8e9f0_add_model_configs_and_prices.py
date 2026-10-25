"""add model configs and versioned prices

Revision ID: z5b6c7d8e9f0
Revises: z3f4a5b6c7d8

模型控制面两张表（phase-8 §5 半迁移覆盖层）：`model_configs`（启停/展示名/限额/
灰度/熔断）与 `model_prices`（版本化 CNY 单价）。种子价格取自代码目录中
DeepSeek 两个模型的静态定价（agnes 系列代码目录无价，不造数）。
"""

from collections.abc import Sequence
from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op

revision: str = "z5b6c7d8e9f0"
down_revision: str | None = "z3f4a5b6c7d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 与 app/services/ai_service.py AVAILABLE_MODELS 中的静态定价保持一致；
# 代码目录变更时由管理员经 /admin/models/{key}/prices 落新版本，不回改本迁移
_SEED_PRICES: list[tuple[str, dict[str, float | None]]] = [
    (
        "deepseek-v4-flash",
        {
            "input": 1.0,
            "output": 2.0,
            "cached_input": 0.02,
            "reasoning": None,
            "embedding": None,
            "image": None,
            "audio": None,
        },
    ),
    (
        "deepseek-v4-pro",
        {
            "input": 3.0,
            "output": 6.0,
            "cached_input": 0.025,
            "reasoning": None,
            "embedding": None,
            "image": None,
            "audio": None,
        },
    ),
]


def upgrade() -> None:
    """建模型控制面两张表并种子化已知价格。"""

    op.create_table(
        "model_configs",
        sa.Column("model_key", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("daily_token_limit", sa.Integer(), nullable=True),
        sa.Column("gray_tenant_ids", sa.JSON(), nullable=True),
        sa.Column("gray_user_ids", sa.JSON(), nullable=True),
        sa.Column("fallback_model_key", sa.String(length=64), nullable=True),
        sa.Column("circuit_state", sa.String(length=16), nullable=False, server_default="closed"),
        sa.Column("circuit_reason", sa.String(length=255), nullable=True),
        sa.Column("circuit_opened_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("model_key"),
    )
    op.create_table(
        "model_prices",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("model_key", sa.String(length=64), nullable=False),
        sa.Column("prices", sa.JSON(), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_model_prices_key_from", "model_prices", ["model_key", "effective_from"])
    op.add_column(
        "agent_runs",
        sa.Column("requested_model", sa.String(length=100), nullable=True),
    )
    seeded_at = datetime.now(timezone.utc).isoformat()
    for model_key, prices in _SEED_PRICES:
        op.execute(
            sa.text(
                "INSERT INTO model_prices (model_key, prices, effective_from, created_by) "
                "VALUES (:key, CAST(:prices AS jsonb), CAST(:at AS timestamptz), 'migration')"
            ).bindparams(key=model_key, prices=_json_dumps(prices), at=seeded_at)
        )


def _json_dumps(value: dict[str, float | None]) -> str:
    import json

    return json.dumps(value)


def downgrade() -> None:
    """删除模型控制面两张表与 requested_model 列。"""

    op.drop_column("agent_runs", "requested_model")
    op.drop_index("ix_model_prices_key_from", table_name="model_prices")
    op.drop_table("model_prices")
    op.drop_table("model_configs")
