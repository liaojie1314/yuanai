"""运营模型控制面的薄路由。"""

from fastapi import APIRouter, Depends

from app.api.deps import DB, require_permission
from app.models.user import User
from app.schemas.admin_models import (
    CircuitRequest,
    ModelConfigPatch,
    ModelListResponse,
    PricePutRequest,
)
from app.services.governance import admin_models

router = APIRouter(prefix="/admin/models", tags=["admin"])


@router.get("", response_model=ModelListResponse)
async def list_models(
    db: DB, _: User = Depends(require_permission("admin.models:read"))
) -> ModelListResponse:
    """返回模型目录与治理覆盖配置。"""
    return await admin_models.list_models(db)


@router.put("/{model_key}", status_code=204)
@router.patch("/{model_key}", status_code=204)
async def put_model(
    model_key: str,
    req: ModelConfigPatch,
    db: DB,
    actor: User = Depends(require_permission("admin.models:write")),
) -> None:
    """更新模型治理配置。"""
    await admin_models.put_model(model_key, req, db, actor)


@router.post("/{model_key}/prices", status_code=204)
async def put_price(
    model_key: str,
    req: PricePutRequest,
    db: DB,
    actor: User = Depends(require_permission("admin.models:write")),
) -> None:
    """新增经过金额边界校验的价格版本。"""
    await admin_models.put_price(model_key, req, db, actor)


@router.post("/{model_key}/circuit", status_code=204)
async def set_circuit(
    model_key: str,
    req: CircuitRequest,
    db: DB,
    actor: User = Depends(require_permission("admin.models:write")),
) -> None:
    """熔断或恢复模型。"""
    await admin_models.set_circuit(model_key, req, db, actor)
