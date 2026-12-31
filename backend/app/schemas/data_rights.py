"""普通用户数据权利响应，不序列化凭据或后台专有字段。"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

DataScope = Literal[
    "conversations", "runs", "memories", "knowledge", "skills", "automations", "all_account"
]
DataOperation = Literal["export", "delete", "purge_local"]
DataJobStatus = Literal["pending", "running", "completed", "failed"]
RetentionDays = Annotated[int, Field(strict=True, ge=1, le=3650)]


class DataRightsSchema(BaseModel):
    """数据权利接口的驼峰命名合同。"""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True, extra="forbid"
    )


class DataDeleteRequest(DataRightsSchema):
    """删除必须显式指定范围并二次确认。"""

    scope: DataScope
    confirmed: Literal[True]


class LocalPurgeRequest(DataRightsSchema):
    """远程删除本机正文前的明确确认。"""

    confirmed: Literal[True]


class DataJobResponse(DataRightsSchema):
    """任务进度只含摘要；导出内容必须另外经过所有权检查后下载。"""

    id: uuid.UUID
    operation: DataOperation
    scope: DataScope
    status: DataJobStatus
    progress: int
    completed_items: int
    total_items: int
    node_id: uuid.UUID | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None
    expires_at: datetime | None
    download_available: bool = False
    receipt_token: str | None = None


class DataJobPage(DataRightsSchema):
    """当前用户的数据任务记录。"""

    jobs: list[DataJobResponse]
    total: int


class DataRetentionUpdate(DataRightsSchema):
    """只修改明确给出的期限，null 清除用户设置。"""

    conversations_days: RetentionDays | None = None
    screenshot_days: RetentionDays | None = None
    tool_log_days: RetentionDays | None = None
    artifact_days: RetentionDays | None = None


class DataRetentionResponse(DataRetentionUpdate):
    """策略以及周期清理的最近消费结果。"""

    default_artifact_days: int | None = None
    last_swept_at: datetime | None = None
    last_error: str | None = None


class LocalNodeResponse(DataRightsSchema):
    """已登记设备与本地记忆占用；节点未报告字节量时不捏造。"""

    id: uuid.UUID
    name: str
    platform: str
    app_version: str
    protocol_version: str | None
    required_protocol_version: str
    status: str
    last_seen_at: datetime | None
    paired: bool
    local_memory_count: int
    local_memory_bytes: int | None = None
    can_purge: bool


class LocalNodePage(DataRightsSchema):
    """节点清单与无法定位设备的历史本机记忆数量。"""

    nodes: list[LocalNodeResponse]
    total: int
    unassigned_memory_count: int
