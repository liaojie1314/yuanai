"""个人用量响应，只返回汇总与自有资源名称。"""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_serializer
from pydantic.alias_generators import to_camel

UsagePeriod = Literal["today", "month"]
UsageGroup = Literal["model", "assistant", "automation"]


class UsageBreakdown(BaseModel):
    """已结算费用分组；已删除资源的名称可以为空。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    key: str | None
    label: str | None
    tokens: int
    cost_cny: Decimal

    @field_serializer("cost_cny")
    def serialize_cost(self, value: Decimal) -> str:
        """保留账本精度并避免科学计数法。"""
        return format(value, "f")


class MeUsageResponse(BaseModel):
    """预算窗口中的模型账本、调用次数及当前文件占用。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    period: UsagePeriod
    group_by: UsageGroup
    since: datetime
    timezone: Literal["UTC"] = "UTC"
    runs: int
    tokens: int
    cost_cny: Decimal
    reserved_tokens: int
    reserved_cost_cny: Decimal
    tool_calls: int
    storage_bytes: int
    breakdown: list[UsageBreakdown]
    breakdown_total: int

    @field_serializer("cost_cny", "reserved_cost_cny")
    def serialize_cost(self, value: Decimal) -> str:
        """金额不通过浮点数转换。"""
        return format(value, "f")
