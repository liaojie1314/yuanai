"""用户预算：软提醒与硬上限（phase-8 §3.3）。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Integer, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class UserBudget(Base):
    """用户级预算上限；未设置（无行或列空）= 不限，仅受平台默认约束。

    硬上限触发后现有 Run 进入 waiting_budget，预算窗口重置后由恢复逻辑转回。
    绝不静默换便宜模型。
    """

    __tablename__ = "user_budgets"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    monthly_token_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    monthly_cost_cny_limit: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    daily_cost_cny_limit: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    # 达到该百分比时发软提醒（对上述各限分别适用）
    soft_warn_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=80)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
