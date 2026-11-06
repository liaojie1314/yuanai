"""运营后台模型控制面：配置读写、价格版本与熔断（phase-8 §5）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator
from pydantic.alias_generators import to_camel
from sqlalchemy import select

from app.api.deps import DB, require_permission
from app.models.model_config import ModelConfig, ModelPrice
from app.models.user import User
from app.services.governance import audit_service, model_registry_service

router = APIRouter(prefix="/admin/models", tags=["admin"])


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


@router.get("", response_model=ModelListResponse)
async def list_models(
    db: DB, _: User = Depends(require_permission("admin.models:read"))
) -> ModelListResponse:
    configs = (
        (await db.execute(select(ModelConfig).order_by(ModelConfig.model_key))).scalars().all()
    )
    return ModelListResponse(
        configs=[
            ModelConfigItem(
                modelKey=c.model_key,
                displayName=c.display_name,
                enabled=c.enabled,
                dailyTokenLimit=c.daily_token_limit,
                grayTenantIds=c.gray_tenant_ids,
                grayUserIds=c.gray_user_ids,
                fallbackModelKey=c.fallback_model_key,
                data_region=c.data_region,
                circuitState=c.circuit_state,
                circuitReason=c.circuit_reason,
            )
            for c in configs
        ],
        catalog=await model_registry_service.effective_models(db),
    )


@router.put("/{model_key}", status_code=204)
async def put_model(
    model_key: str,
    req: ModelConfigPatch,
    db: DB,
    actor: User = Depends(require_permission("admin.models:write")),
) -> None:
    if model_registry_service.code_catalog(model_key) is None:
        raise HTTPException(404, {"code": "MODEL_NOT_FOUND", "message": "模型不在代码目录"})
    config = await db.get(ModelConfig, model_key)
    if config is None:
        config = ModelConfig(model_key=model_key)
        db.add(config)
    if req.display_name is not None:
        config.display_name = req.display_name
    if req.enabled is not None:
        config.enabled = req.enabled
    if req.daily_token_limit is not None:
        config.daily_token_limit = req.daily_token_limit
    if req.gray_tenant_ids is not None:
        config.gray_tenant_ids = req.gray_tenant_ids
    if req.gray_user_ids is not None:
        config.gray_user_ids = req.gray_user_ids
    if req.fallback_model_key is not None:
        config.fallback_model_key = req.fallback_model_key
    if req.data_region is not None:
        config.data_region = req.data_region
    config.updated_by = str(actor.id)
    await audit_service.record(
        db,
        action="admin.model.update",
        actor=actor,
        tenant_id=actor.tenant_id,
        resource_type="model_config",
        resource_id=model_key,
        outcome="success",
        detail={"enabled": req.enabled},
    )
    await db.commit()


@router.post("/{model_key}/prices", status_code=204)
async def put_price(
    model_key: str,
    req: PricePutRequest,
    db: DB,
    actor: User = Depends(require_permission("admin.models:write")),
) -> None:
    """落一条新价格版本，立即生效（effective_from=now）。"""

    if model_registry_service.code_catalog(model_key) is None:
        raise HTTPException(404, {"code": "MODEL_NOT_FOUND", "message": "模型不在代码目录"})
    db.add(
        ModelPrice(
            model_key=model_key,
            prices={
                "input": req.input,
                "output": req.output,
                "cached_input": req.cached_input,
                "reasoning": req.reasoning,
                "embedding": req.embedding,
                "image": req.image,
                "audio": req.audio,
            },
            effective_from=datetime.now(UTC),
            created_by=str(actor.id),
        )
    )
    await audit_service.record(
        db,
        action="admin.model.price",
        actor=actor,
        tenant_id=actor.tenant_id,
        resource_type="model_price",
        resource_id=model_key,
        outcome="success",
        detail={"input": req.input, "output": req.output},
    )
    await db.commit()


@router.post("/{model_key}/circuit", status_code=204)
async def set_circuit(
    model_key: str,
    req: CircuitRequest,
    db: DB,
    actor: User = Depends(require_permission("admin.models:write")),
) -> None:
    """熔断（open）或恢复（closed）；原因必填在 open 时。"""

    if req.state == "open":
        if not req.reason:
            raise HTTPException(422, {"code": "REASON_REQUIRED", "message": "熔断必须填原因"})
        await model_registry_service.open_circuit(db, model_key, req.reason, str(actor.id))
    elif req.state == "closed":
        await model_registry_service.close_circuit(db, model_key, str(actor.id))
    else:
        raise HTTPException(422, {"code": "STATE_INVALID", "message": "state 只能 open/closed"})
    await audit_service.record(
        db,
        action="admin.model.circuit",
        actor=actor,
        tenant_id=actor.tenant_id,
        resource_type="model_config",
        resource_id=model_key,
        outcome="success",
        detail={"state": req.state, "reason": req.reason},
    )
    await db.commit()
