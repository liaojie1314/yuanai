"""add mfa recovery ref

Revision ID: z8a9b0c1d2e3
Revises: z7d8e9f0a1b2

MFA 恢复码哈希记录的密文引用列（phase-8 §9.2）。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "z8a9b0c1d2e3"
down_revision: str | None = "z7d8e9f0a1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """加 users.mfa_recovery_ref。"""

    op.add_column("users", sa.Column("mfa_recovery_ref", sa.String(length=255), nullable=True))


def downgrade() -> None:
    """去掉该列。"""

    op.drop_column("users", "mfa_recovery_ref")
