"""运营后台 feature flag / kill switch 管理（phase-8 §11）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy import select

from app.api.deps import DB, require_permission
from app.models.feature_flag import FeatureFlag
from app.models.user import User
from app.services.governance import audit_service, flag_service
from app.services.governance.gov_metrics import GOV_KILL_SWITCH_ACTIONS_TOTAL

router = APIRouter(prefix="/admin/feature-flags", tags=["admin"])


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
    rollout_percent: int | None = None
    tenant_ids: list[str] | None = None
    user_ids: list[str] | None = None
    client_versions: list[str] | None = None


@router.get(
    "",
    response_model=FlagListResponse,
    dependencies=[Depends(require_permission("admin.flags:read"))],
)
async def list_flags(db: DB) -> FlagListResponse:
    rows = (await db.execute(select(FeatureFlag).order_by(FeatureFlag.key))).scalars().all()
    return FlagListResponse(
        flags=[
            FlagItem(
                key=f.key,
                description=f.description,
                enabled=f.enabled,
                rollout_percent=f.rollout_percent,
                tenant_ids=f.tenant_ids,
                user_ids=f.user_ids,
                client_versions=f.client_versions,
                updated_by=f.updated_by,
            )
            for f in rows
        ]
    )


@router.put(
    "/{key}", status_code=204, dependencies=[Depends(require_permission("admin.flags:write"))]
)
async def put_flag(
    key: str,
    req: FlagPatchRequest,
    db: DB,
    actor: User = Depends(require_permission("admin.flags:write")),
) -> None:
    """更新 flag（kill switch 写路径）；变更进审计并即时失效各进程缓存。"""

    existing = await db.get(FeatureFlag, key)
    created = existing is None
    try:
        await flag_service.upsert_flag(
            db,
            key,
            description=req.description
            if req.description is not None
            else (existing.description if existing else ""),
            enabled=req.enabled
            if req.enabled is not None
            else (existing.enabled if existing else False),
            rollout_percent=req.rollout_percent
            if req.rollout_percent is not None
            else (existing.rollout_percent if existing else None),
            tenant_ids=req.tenant_ids
            if req.tenant_ids is not None
            else (existing.tenant_ids if existing else None),
            user_ids=req.user_ids
            if req.user_ids is not None
            else (existing.user_ids if existing else None),
            client_versions=req.client_versions
            if req.client_versions is not None
            else (existing.client_versions if existing else None),
            updated_by=str(actor.id),
        )
    except ValueError as error:
        raise HTTPException(
            status_code=422,
            detail={"code": str(error), "message": "此开关没有可信的客户端版本来源"},
        ) from error
    if key.startswith(("tool.", "model.", "node.")) or key == "agent.paused":
        GOV_KILL_SWITCH_ACTIONS_TOTAL.inc(target=key.split(".", 1)[0])
    await audit_service.record(
        db,
        action="admin.flag.update",
        actor=actor,
        tenant_id=actor.tenant_id,
        resource_type="feature_flag",
        resource_id=key,
        outcome="success",
        detail={"enabled": req.enabled, "created": created},
    )
    await db.commit()
