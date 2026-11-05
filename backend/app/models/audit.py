"""只允许追加的审计事件与可校验哈希链。"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, Index, Integer, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AuditOutcome(enum.StrEnum):
    """审计事件结果。"""

    success = "success"
    failure = "failure"
    denied = "denied"


class AuditEvent(Base):
    """不可变审计记录：每条含前一条哈希，构成可校验的链。

    触发器 `audit_events_immutable` 在数据库层拒绝 UPDATE/DELETE；
    detail 必须最小化，禁止借审计之名复制正文或凭据。
    """

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_action", "action"),
        Index("ix_audit_events_actor", "actor_user_id"),
        Index("ix_audit_events_occurred_at", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # 不设外键：用户/租户删除后审计痕迹必须保留
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(), nullable=True)
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    resource_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False, default="success")
    detail: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    hash_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=2, server_default="1"
    )
    hash: Mapped[str] = mapped_column(String(64), nullable=False)
