"""安全事件：治理面的可观测信号（策略拒绝、kill switch、预算超限等）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import JSON, BigInteger, DateTime, Enum, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SafetySeverity(StrEnum):
    """安全事件严重级别：admin 安全页按此过滤。"""

    info = "info"
    warning = "warning"
    critical = "critical"


class SafetyEvent(Base):
    """一条治理信号；append 风格，业务代码只插入不更新。

    不设 users/tenants 外键：信号表必须能在主体被删除后保留完整痕迹。
    """

    __tablename__ = "safety_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[SafetySeverity] = mapped_column(
        Enum(SafetySeverity, native_enum=False, length=16),
        nullable=False,
        default=SafetySeverity.info,
    )
    # 信号主体类型（tool/model/node/run 等）与主体标识，便于按主体聚合
    subject_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    subject_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
