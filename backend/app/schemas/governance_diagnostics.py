"""运营诊断响应；正文只有经过授权消费服务处理后才能进入 DTO。"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class DiagnosticSchema(BaseModel):
    """诊断协议的驼峰命名配置，禁止 ORM 自动公开序列化。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class DiagnosticRunInfo(DiagnosticSchema):
    """运行概要与内容哈希，不包含原始错误或目标正文。"""

    id: uuid.UUID
    status: str
    model: str
    requested_model: str | None
    estimated_cost_cny: float
    error_code: str | None
    error_message_hash: str | None
    goal_hash: str
    goal_structure: str
    model_route_reason: str | None
    policy_version_ids: dict[str, int] | None
    reserved_tokens: int
    reserved_cost_cny: float
    queued_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None


class DiagnosticTimelineItem(DiagnosticSchema):
    """仅包含状态机事件元数据的时间线。"""

    sequence: int
    event_type: str
    created_at: datetime


class DiagnosticStepItem(DiagnosticSchema):
    """步骤元数据、输入输出结构与哈希。"""

    sequence: int
    kind: str
    status: str
    error_code: str | None
    error_message_hash: str | None
    input_hash: str | None
    input_structure: dict[str, str]
    output_hash: str | None
    output_structure: dict[str, str]
    started_at: datetime | None
    finished_at: datetime | None


class DiagnosticToolItem(DiagnosticSchema):
    """工具元数据；参数预览仅由当前有效授权允许。"""

    id: uuid.UUID
    tool_name: str
    status: str
    arguments_hash: str
    arguments_structure: dict[str, str]
    arguments_preview: dict[str, object] | None = None
    error_code: str | None
    error_message_hash: str | None
    result_hash: str | None
    result_structure: dict[str, str]
    node_id: uuid.UUID | None
    side_effect: str


class DiagnosticResponse(DiagnosticSchema):
    """诊断包，由服务层逐字段构造。"""

    run: DiagnosticRunInfo
    timeline: list[DiagnosticTimelineItem]
    steps: list[DiagnosticStepItem]
    tools: list[DiagnosticToolItem]
    content_expires_at: datetime | None = None


class RetryResponse(DiagnosticSchema):
    """安全重试新运行的受理结果。"""

    run_id: uuid.UUID
    status: str
