"""运营配置的请求校验与公开响应契约。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class FlagItem(_CamelModel):
    key: str
    description: str
    enabled: bool
    rollout_percent: int | None
    tenant_ids: list[str] | None
    user_ids: list[str] | None
    client_versions: list[str] | None
    updated_by: str | None


class FlagListResponse(_CamelModel):
    flags: list[FlagItem]


class FlagPatchRequest(_CamelModel):
    description: str | None = None
    enabled: bool | None = None
    rollout_percent: int | None = Field(default=None, ge=0, le=100)
    tenant_ids: list[str] | None = None
    user_ids: list[str] | None = None
    client_versions: list[str] | None = None
