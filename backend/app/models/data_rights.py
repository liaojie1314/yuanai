"""用户数据权利任务与保留期限；业务删除不触碰计费和不可变审计。"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class DataJob(Base):
    """可在进程重启后继续的导出、删除和本机清除任务。"""

    __tablename__ = "data_jobs"
    __table_args__ = (
        Index("ix_data_jobs_owner_created", "tenant_id", "user_id", "created_at"),
        Index("ix_data_jobs_status_created", "status", "created_at"),
        CheckConstraint(
            "operation IN ('export', 'delete', 'purge_local')", name="ck_data_jobs_operation"
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed')", name="ck_data_jobs_status"
        ),
        CheckConstraint("progress BETWEEN 0 AND 100", name="ck_data_jobs_progress"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # 注销后仍保留最小完成回执，不能让用户级联删除任务本身。
    user_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    tenant_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    node_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    progress: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    completed_items: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    total_items: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    stage: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(String(100), nullable=True)
    payload: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    receipt_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DataRetention(Base):
    """按用户消费的保留策略，空值不额外设置期限。"""

    __tablename__ = "data_retentions"
    __table_args__ = (
        Index("ix_data_retentions_tenant", "tenant_id"),
        *(
            CheckConstraint(
                f"{field} IS NULL OR {field} BETWEEN 1 AND 3650",
                name=f"ck_data_retentions_{field}",
            )
            for field in ("conversations_days", "screenshot_days", "tool_log_days", "artifact_days")
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), nullable=False)
    conversations_days: Mapped[int | None] = mapped_column(nullable=True)
    screenshot_days: Mapped[int | None] = mapped_column(nullable=True)
    tool_log_days: Mapped[int | None] = mapped_column(nullable=True)
    artifact_days: Mapped[int | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    last_swept_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(100), nullable=True)
