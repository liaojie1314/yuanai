"""预算输入与响应，精度与数据库的 Numeric(12, 4) 一致。"""

from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_serializer
from pydantic.alias_generators import to_camel

BudgetAmount = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=4, allow_inf_nan=False)]


class UserBudgetUpdate(BaseModel):
    """仅更新给出的字段，金额和 token 上限的 null 表示清空。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    monthly_token_limit: StrictInt | None = Field(default=None, ge=0, le=2147483647)
    monthly_cost_cny_limit: BudgetAmount | None = None
    daily_cost_cny_limit: BudgetAmount | None = None
    soft_warn_percent: StrictInt = Field(default=80, ge=1, le=100)


class UserBudgetResponse(UserBudgetUpdate):
    """返回完整配置，金额使用十进制字符串，空值保留。"""

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("monthly_cost_cny_limit", "daily_cost_cny_limit")
    def serialize_amount(self, value: Decimal | None) -> str | None:
        """避免金额经 JSON 浮点数往返丢失精度。"""
        return format(value, "f") if value is not None else None
