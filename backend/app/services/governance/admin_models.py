"""运营配置变更经统一服务校验、审计和提交。"""

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.model_config import ModelConfig, ModelPrice
from app.models.user import User
from app.schemas.admin_models import (
    CircuitRequest,
    ModelConfigItem,
    ModelConfigPatch,
    ModelListResponse,
    PricePutRequest,
)
from app.services.governance import audit_service, model_registry_service


async def list_models(db: AsyncSession) -> ModelListResponse:
    """返回脱敏模型覆盖配置与运行时目录。"""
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


async def put_model(
    model_key: str,
    req: ModelConfigPatch,
    db: AsyncSession,
    actor: User,
) -> None:
    """更新已提供的模型治理字段，空值保留清除语义。"""
    if model_registry_service.code_catalog(model_key) is None:
        raise HTTPException(404, {"code": "MODEL_NOT_FOUND", "message": "模型不在代码目录"})
    config = await db.get(ModelConfig, model_key)
    if config is None:
        config = ModelConfig(model_key=model_key)
        db.add(config)
    if "enabled" in req.model_fields_set and req.enabled is None:
        raise HTTPException(422, {"code": "ENABLED_REQUIRED", "message": "启停状态不能为空"})
    for field in req.model_fields_set:
        setattr(config, field, getattr(req, field))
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


async def put_price(
    model_key: str,
    req: PricePutRequest,
    db: AsyncSession,
    actor: User,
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


async def set_circuit(
    model_key: str,
    req: CircuitRequest,
    db: AsyncSession,
    actor: User,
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
