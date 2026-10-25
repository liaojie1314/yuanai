"""策略版本：平台→租户→用户→助理四级，只紧不松（phase-8 §6）。"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class PolicyScope(enum.StrEnum):
    """策略层级；下层只能收紧上层。"""

    platform = "platform"
    tenant = "tenant"
    user = "user"
    assistant = "assistant"


class PolicyVersion(Base):
    """一份不可变的策略快照；写入即新版本，回滚 = 引用旧版本。"""

    __tablename__ = "policy_versions"
    __table_args__ = (
        # 同一作用域内版本号唯一（scope + 全部主体列为组合键，空主体用哨兵值区分）
        UniqueConstraint(
            "scope",
            "tenant_id",
            "user_id",
            "assistant_id",
            "version",
            name="uq_policy_versions_scope_version",
        ),
        Index("ix_policy_versions_lookup", "scope", "tenant_id", "user_id", "assistant_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    assistant_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    rules: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
