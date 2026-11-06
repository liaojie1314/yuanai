"""运营用户、租户、安全与审计查询的显式响应契约。"""

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class AdminUserItem(_CamelModel):
    """用户行（不含邮箱验证等敏感细节）。"""

    id: uuid.UUID
    email: str
    username: str
    role: str
    is_active: bool
    mfa_enabled: bool
    created_at: str


class AdminUserListResponse(_CamelModel):
    users: list[AdminUserItem]
    total: int


class AdminUserPatchRequest(_CamelModel):
    """角色变更或停用；role 必须在 7 值白名单内。"""

    role: str | None = None
    is_active: bool | None = None


class TenantItem(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: uuid.UUID
    name: str
    namespace: str
    kind: str
    members: int


class TenantListResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    tenants: list[TenantItem]


class AuditItem(BaseModel):
    """审计事件行。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: int
    occurred_at: str
    actor_user_id: uuid.UUID | None
    actor_role: str | None
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    detail: dict[str, Any] | None


class AuditListResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    events: list[AuditItem]
    total: int
    chain_valid: bool


class SafetyItem(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: int
    kind: str
    severity: str
    user_id: uuid.UUID | None
    tenant_id: uuid.UUID | None
    subject_type: str | None
    subject_id: str | None
    detail: dict[str, Any] | None
    created_at: str


class SafetyListResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    events: list[SafetyItem]
