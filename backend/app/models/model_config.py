"""模型控制面：DB 配置叠加层与版本化价格。"""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import JSON, DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class CircuitState(enum.StrEnum):
    """Provider 熔断状态。"""

    closed = "closed"
    open = "open"


class ModelConfig(Base):
    """模型治理配置：代码 adapter 仍是能力真源，本表只做启停/限额/灰度/熔断覆盖。

    无配置行的模型沿用代码目录默认行为。
    """

    __tablename__ = "model_configs"

    model_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 关闭后新请求拒绝 MODEL_DISABLED；运行中请求按既有策略收尾
    enabled: Mapped[bool] = mapped_column(nullable=False, default=True)
    data_region: Mapped[str | None] = mapped_column(String(64), nullable=True)
    daily_token_limit: Mapped[int | None] = mapped_column(nullable=True)
    # 灰度白名单（UUID 字符串列表）；两者皆空 = 全量
    gray_tenant_ids: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    gray_user_ids: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # 能力对齐时才允许 fallback（见 model_registry_service）
    fallback_model_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    circuit_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default=CircuitState.closed.value
    )
    circuit_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    circuit_opened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


# 价格键固定七类；值为 CNY 单价（文本按每百万 token，图像音频按每千次），无价键留 null
PRICE_KINDS = ("input", "output", "cached_input", "reasoning", "embedding", "image", "audio")


class ModelPrice(Base):
    """版本化模型单价：查价取 effective_from <= 时点的最新一条，历史 Run 用当时价。"""

    __tablename__ = "model_prices"
    __table_args__ = (Index("ix_model_prices_key_from", "model_key", "effective_from"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    model_key: Mapped[str] = mapped_column(String(64), nullable=False)
    prices: Mapped[dict[str, float | None]] = mapped_column(JSON, nullable=False)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
