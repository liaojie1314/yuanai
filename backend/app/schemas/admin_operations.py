"""运营审批、自动化和执行节点的脱敏响应契约。"""

import uuid

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class AdminModel(BaseModel):
    """运营响应统一使用 camelCase。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class ApprovalRow(AdminModel):
    """跨用户审批视图；只带工具名与风险，不带参数预览（脱敏红线）。"""

    id: uuid.UUID
    user_id: uuid.UUID
    tool_name: str
    risk_level: str
    status: str
    created_at: str
    decided_at: str | None


class ApprovalListResponse(AdminModel):
    approvals: list[ApprovalRow]
    total: int


class AutomationRow(AdminModel):
    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    status: str
    runs: int
    succeeded: int
    last_triggered_at: str | None
    cost_cny: float


class AutomationListResponse(AdminModel):
    automations: list[AutomationRow]


class NodeJob(AdminModel):
    """节点当前任务仅展示工具名与状态。"""

    id: uuid.UUID
    tool_name: str
    status: str


class NodeItem(AdminModel):
    id: uuid.UUID
    name: str | None
    status: str
    last_seen_at: str | None
    platform: str
    app_version: str
    protocol_version: str | None
    required_protocol_version: str
    active_job_count: int
    current_jobs: list[NodeJob]


class NodeListResponse(AdminModel):
    nodes: list[NodeItem]
