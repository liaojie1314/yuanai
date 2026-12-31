"""Feature flag：kill switch 与灰度发布的持久化开关。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class FeatureFlag(Base):
    """治理开关：全局 enabled 叠加租户/用户/客户端版本/百分比四层作用域。

    作用域条件同时存在时必须全部通过（AND）；写路径必须 bump Redis 版本键
    `gov:flags:version`，让所有进程的评估缓存立即失效（kill switch 语义）。
    """

    __tablename__ = "feature_flags"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # 0-100 的稳定百分比灰度（user_id 哈希分桶）；NULL 表示不做分桶
    rollout_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 租户白名单（UUID 字符串列表）；空列表或 NULL 表示不启用该层过滤
    tenant_ids: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # 用户白名单（UUID 字符串列表）；空列表或 NULL 表示不启用该层过滤
    user_ids: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # 客户端版本 semver 区间列表，如 [">=1.2.0 <2.0.0", "^1.4.0"]；任一区间命中即通过
    client_versions: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # 变更人标识（用户 id 或运营账号名），不设外键以保持开关表自洽
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
