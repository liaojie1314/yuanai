"""死信运营接口只暴露标识、错误分类与恢复状态。"""

import uuid

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class DlqEntry(BaseModel):
    """原始 Redis 载荷不回传，畸形消息仍有稳定 ID 可追踪。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)
    id: str
    run_id: uuid.UUID | None = None
    error_code: str | None = None
    retry_count: int | None = None
    state: str


class DlqResponse(BaseModel):
    """包含待处理和已认领但尚未确认的死信。"""

    items: list[DlqEntry]


class ReconciliationRequest(BaseModel):
    """人工对账只登记原因，不把未知副作用强制改成成功。"""

    note: str = Field(min_length=1, max_length=500)
