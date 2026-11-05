"""break-glass 紧急访问窗口与用户主动诊断授权的 ORM 模型。

同一张表承载两条授权通道：运营发起、安全管理员批准的紧急窗口，
以及用户本人针对单个 Run 的主动诊断授权；两者的消费出口一致。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class BreakGlassStatus(StrEnum):
    """授权窗口生命周期状态。"""

    pending = "pending"
    approved = "approved"
    denied = "denied"
    expired = "expired"
    revoked = "revoked"


class BreakGlassRequest(Base):
    """一次诊断授权：目标用户、限定字段、时限与审批痕迹。"""

    __tablename__ = "break_glass_requests"
    __table_args__ = (
        Index("ix_break_glass_requests_target_status", "target_user_id", "status"),
        Index("ix_break_glass_requests_target_run", "target_user_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # 授权作用的目标用户；用户注销后其窗口随之失效
    target_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 发起人：紧急窗口为运营角色，用户授权即用户本人
    requested_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # 关联工单号；用户主动授权通道固定为 user-grant
    ticket: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # 授权放开的诊断字段清单（白名单校验在服务层），其余字段恒为哈希
    fields: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    # 用户主动授权通道绑定的单个 Run；不加外键，Run 删除不回收授权痕迹
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(), nullable=True, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[BreakGlassStatus] = mapped_column(
        Enum(BreakGlassStatus, native_enum=False, length=16),
        nullable=False,
        default=BreakGlassStatus.pending,
        index=True,
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 批准时是否通过 TOTP 二次认证；用户主动授权恒为 False
    mfa_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
