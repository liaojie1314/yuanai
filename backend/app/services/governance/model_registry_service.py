"""模型注册服务：代码目录 ⨝ DB 配置 ⨝ 版本化价格（phase-8 §5 半迁移覆盖层）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.model_config import CircuitState, ModelConfig, ModelPrice
from app.models.user import User
from app.services.ai_service import AVAILABLE_MODELS
from app.services.governance import flag_service


class ModelGovernanceError(Exception):
    """模型不可用。

    code 取 MODEL_DISABLED / MODEL_CIRCUIT_OPEN / MODEL_GRAY_EXCLUDED / MODEL_NOT_FOUND。
    """

    def __init__(self, code: str, model_key: str) -> None:
        super().__init__(f"{code}: {model_key}")
        self.code = code
        self.model_key = model_key


def code_catalog(model_key: str) -> dict[str, Any] | None:
    """从代码目录取模型定义（能力真源）。"""

    for item in AVAILABLE_MODELS:
        if item.get("id") == model_key:
            return item
    return None


def capability_compatible(requested: dict[str, Any], candidate: dict[str, Any]) -> bool:
    """fallback 能力约束：候选不得低于请求模型的能力（vision/files/上下文/特化能力）。"""

    if candidate.get("capability") is not None:
        return False
    if bool(candidate.get("supports_vision")) < bool(requested.get("supports_vision")):
        return False
    if bool(candidate.get("supports_files")) < bool(requested.get("supports_files")):
        return False
    return int(candidate.get("context_length") or 0) >= int(requested.get("context_length") or 0)


async def effective_models(db: AsyncSession, user: User | None = None) -> list[dict[str, Any]]:
    """返回当前用户可用的模型目录（代码目录叠加 DB 配置，剔除不可用项）。"""

    configs = {cfg.model_key: cfg for cfg in (await db.execute(select(ModelConfig))).scalars()}
    result: list[dict[str, Any]] = []
    for item in AVAILABLE_MODELS:
        key = str(item["id"])
        cfg = configs.get(key)
        if cfg is not None:
            if not cfg.enabled or cfg.circuit_state == CircuitState.open.value:
                continue
            if not _gray_allows(cfg, user):
                continue
            merged = dict(item)
            if cfg.display_name:
                merged["name"] = cfg.display_name
            result.append(merged)
        else:
            result.append(dict(item))
    return result


def _gray_allows(cfg: ModelConfig, user: User | None) -> bool:
    """灰度判定：白名单为空 = 全量；非空时租户与用户任一命中即可。"""

    tenants = cfg.gray_tenant_ids or []
    users = cfg.gray_user_ids or []
    if not tenants and not users:
        return True
    if user is None:
        return False
    return str(user.tenant_id) in tenants or str(user.id) in users


async def price_for(
    db: AsyncSession, model_key: str, at: datetime | None = None
) -> dict[str, float | None] | None:
    """取模型在指定时点的价格版本；无任何版本返回 None（诚实无价，不填 0）。"""

    moment = at or datetime.now(UTC)
    row = (
        await db.execute(
            select(ModelPrice)
            .where(ModelPrice.model_key == model_key, ModelPrice.effective_from <= moment)
            .order_by(ModelPrice.effective_from.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    prices = dict(row.prices)
    return {
        kind: prices.get(kind)
        for kind in ("input", "output", "cached_input", "reasoning", "embedding", "image", "audio")
    }


async def check_model_available(db: AsyncSession, model_key: str, user: User | None = None) -> None:
    """校验模型可被新请求使用，不可用抛 ModelGovernanceError。"""

    if code_catalog(model_key) is None:
        raise ModelGovernanceError("MODEL_NOT_FOUND", model_key)
    if await flag_service.enabled(db, f"model.{model_key}.disabled", user):
        raise ModelGovernanceError("MODEL_DISABLED", model_key)
    cfg = (
        await db.execute(select(ModelConfig).where(ModelConfig.model_key == model_key))
    ).scalar_one_or_none()
    if cfg is not None:
        if not cfg.enabled:
            raise ModelGovernanceError("MODEL_DISABLED", model_key)
        if cfg.circuit_state == CircuitState.open.value:
            raise ModelGovernanceError("MODEL_CIRCUIT_OPEN", model_key)
        if not _gray_allows(cfg, user):
            raise ModelGovernanceError("MODEL_GRAY_EXCLUDED", model_key)


async def resolve_model(
    db: AsyncSession, requested: str, user: User | None = None
) -> tuple[str, str | None]:
    """解析用户请求的模型：不可用且配置了能力对齐的 fallback 时改道，否则抛错。

    返回 (实际模型, 改道原因)；未改道时原因为 None。
    """

    try:
        await check_model_available(db, requested, user)
        return requested, None
    except ModelGovernanceError as error:
        requested_spec = code_catalog(requested)
        if requested_spec is None:
            raise
        cfg = (
            await db.execute(select(ModelConfig).where(ModelConfig.model_key == requested))
        ).scalar_one_or_none()
        fallback_key = cfg.fallback_model_key if cfg is not None else None
        if fallback_key is None or fallback_key == requested:
            raise
        fallback_spec = code_catalog(fallback_key)
        if fallback_spec is None or not capability_compatible(requested_spec, fallback_spec):
            raise
        await check_model_available(db, fallback_key, user)
        return fallback_key, f"{error.code}:FallbackTo:{fallback_key}"


async def open_circuit(
    db: AsyncSession, model_key: str, reason: str, updated_by: str
) -> ModelConfig:
    """熔断模型：新请求停止使用，运行中请求按既有策略收尾。"""

    cfg = await _ensure_config(db, model_key, updated_by)
    cfg.circuit_state = CircuitState.open.value
    cfg.circuit_reason = reason[:255]
    cfg.circuit_opened_at = datetime.now(UTC)
    cfg.updated_by = updated_by
    await db.flush()
    return cfg


async def close_circuit(db: AsyncSession, model_key: str, updated_by: str) -> ModelConfig:
    """解除熔断。"""

    cfg = await _ensure_config(db, model_key, updated_by)
    cfg.circuit_state = CircuitState.closed.value
    cfg.circuit_reason = None
    cfg.circuit_opened_at = None
    cfg.updated_by = updated_by
    await db.flush()
    return cfg


async def _ensure_config(db: AsyncSession, model_key: str, updated_by: str) -> ModelConfig:
    """取或建配置行（首次治理某模型时懒建）。"""

    cfg = (
        await db.execute(select(ModelConfig).where(ModelConfig.model_key == model_key))
    ).scalar_one_or_none()
    if cfg is None:
        cfg = ModelConfig(model_key=model_key, updated_by=updated_by)
        db.add(cfg)
        await db.flush()
    return cfg
