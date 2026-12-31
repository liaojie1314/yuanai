from fastapi import APIRouter

from app.api.deps import DB, CurrentUser
from app.services.governance import model_registry_service

router = APIRouter(prefix="/models", tags=["models"])


@router.get("")
async def list_models(current_user: CurrentUser, db: DB) -> dict[str, object]:
    """返回叠加治理配置后的可用模型目录（启停/熔断/灰度生效）。"""

    return {"models": await model_registry_service.effective_models(db, current_user)}
