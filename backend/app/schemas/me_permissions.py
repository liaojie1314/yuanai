"""当前用户的授权配置与紧急控制响应，不包含连接凭据或资源正文。"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictBool
from pydantic.alias_generators import to_camel

PermissionKind = Literal["tool", "connection", "device", "memory", "automation"]
RevokeKind = Literal["connections", "devices"]


class PermissionItem(BaseModel):
    """可管理的授权记录；最近使用未知时保留空值。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: uuid.UUID
    kind: PermissionKind
    name: str
    scopes: list[str]
    execution_location: Literal["cloud", "desktop", "per_tool"]
    granted_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    last_run_id: uuid.UUID | None = None
    revocable: bool = True


class PermissionsResponse(BaseModel):
    """授权列表和完整分类计数；分页不改变分类总量。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    items: list[PermissionItem]
    total: int
    counts: dict[PermissionKind, int]
    agent_paused: bool


class AgentPauseRequest(BaseModel):
    """只接受明确的布尔暂停状态。"""

    model_config = ConfigDict(extra="forbid")

    paused: StrictBool


class AgentPauseResponse(BaseModel):
    """返回服务端实际保存的个人暂停状态。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    agent_paused: bool


class RevocationResponse(BaseModel):
    """本次实际撤销的授权数量。"""

    revoked: int
