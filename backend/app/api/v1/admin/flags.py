"""治理开关的运营读写入口。"""

from fastapi import APIRouter, Depends

from app.api.deps import DB, require_permission
from app.models.user import User
from app.schemas.admin_flags import FlagListResponse, FlagPatchRequest
from app.services.governance import admin_flags

router = APIRouter(prefix="/admin/feature-flags", tags=["admin"])


@router.get(
    "",
    response_model=FlagListResponse,
    dependencies=[Depends(require_permission("admin.flags:read"))],
)
async def list_flags(db: DB) -> FlagListResponse:
    """返回治理开关。"""
    return await admin_flags.list_flags(db)


@router.put("/{key}", status_code=204)
@router.patch("/{key}", status_code=204)
async def put_flag(
    key: str,
    req: FlagPatchRequest,
    db: DB,
    actor: User = Depends(require_permission("admin.flags:write")),
) -> None:
    """明确给出空值时清除灰度条件。"""
    await admin_flags.put_flag(key, req, db, actor)
