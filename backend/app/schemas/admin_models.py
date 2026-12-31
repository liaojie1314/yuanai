"""运营配置的请求校验与公开响应契约。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator
from pydantic.alias_generators import to_camel

from app.services.governance import model_registry_service


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class ModelConfigItem(_CamelModel):
    model_key: str = Field(alias="modelKey")
    display_name: str | None = Field(default=None, alias="displayName")
    enabled: bool = True
    daily_token_limit: int | None = Field(default=None, alias="dailyTokenLimit")
    gray_tenant_ids: list[str] | None = Field(default=None, alias="grayTenantIds")
    gray_user_ids: list[str] | None = Field(default=None, alias="grayUserIds")
    fallback_model_key: str | None = Field(default=None, alias="fallbackModelKey")
    data_region: str | None = Field(default=None, min_length=1, max_length=64)
    circuit_state: str = Field(default="closed", alias="circuitState")
    circuit_reason: str | None = Field(default=None, alias="circuitReason")


class ModelListResponse(_CamelModel):
    configs: list[ModelConfigItem]
    catalog: list[dict[str, Any]]


class ModelConfigPatch(_CamelModel):
    display_name: str | None = Field(default=None, alias="displayName")
    enabled: bool | None = None
    daily_token_limit: int | None = Field(default=None, alias="dailyTokenLimit", ge=0, le=2**31 - 1)
    gray_tenant_ids: list[str] | None = Field(default=None, alias="grayTenantIds")
    gray_user_ids: list[str] | None = Field(default=None, alias="grayUserIds")
    fallback_model_key: str | None = Field(default=None, alias="fallbackModelKey")
    data_region: str | None = Field(default=None, min_length=1, max_length=64)


class PricePutRequest(_CamelModel):
    """新价格版本：input/output 必填（CNY per Mtok），其余可选。"""

    input: FiniteFloat = Field(ge=0)
    output: FiniteFloat = Field(ge=0)
    cached_input: FiniteFloat | None = Field(default=None, ge=0)
    reasoning: FiniteFloat | None = Field(default=None, ge=0)
    embedding: FiniteFloat | None = Field(default=None, ge=0)
    image: FiniteFloat | None = Field(default=None, ge=0)
    audio: FiniteFloat | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_prices(self) -> PricePutRequest:
        """API 与历史价格读取复用同一金额表示边界。"""
        model_registry_service.validate_prices(self.model_dump())
        return self


class CircuitRequest(_CamelModel):
    state: str  # open | closed
    reason: str = ""
