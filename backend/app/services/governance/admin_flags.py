"""运营配置变更经统一服务校验、审计和提交。"""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.feature_flag import FeatureFlag
from app.models.user import User
from app.schemas.admin_flags import FlagItem, FlagListResponse, FlagPatchRequest
from app.services.governance import audit_service, flag_service
from app.services.governance.gov_metrics import GOV_KILL_SWITCH_ACTIONS_TOTAL


async def list_flags(db: AsyncSession) -> FlagListResponse:
    """返回可审计的治理开关状态。"""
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


async def put_flag(
    key: str,
    req: FlagPatchRequest,
    db: AsyncSession,
    actor: User,
) -> None:
    """更新 flag（kill switch 写路径）；变更进审计并即时失效各进程缓存。"""

    existing = await db.get(FeatureFlag, key)
    created = existing is None
    if ("enabled" in req.model_fields_set and req.enabled is None) or (
        "description" in req.model_fields_set and req.description is None
    ):
        raise HTTPException(
            422, {"code": "FLAG_FIELD_REQUIRED", "message": "开关状态和说明不能为空"}
        )
    try:
        await flag_service.upsert_flag(
            db,
            key,
            description=req.description,
            enabled=req.enabled,
            rollout_percent=req.rollout_percent,
            tenant_ids=req.tenant_ids,
            user_ids=req.user_ids,
            client_versions=req.client_versions,
            clear_fields=frozenset(
                field for field in req.model_fields_set if getattr(req, field) is None
            ),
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
