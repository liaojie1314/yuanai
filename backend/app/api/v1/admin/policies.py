"""策略版本管理的权限入口。"""

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, require_permission
from app.models.policy import PolicyScope
from app.models.user import User
from app.schemas.admin_policies import AdminPolicyPage, AdminPolicyVersion, PolicyPublishRequest
from app.services.governance import admin_policies

router = APIRouter(prefix="/admin/policies", tags=["admin"])


@router.get(
    "",
    response_model=AdminPolicyPage,
    dependencies=[Depends(require_permission("admin.policies:read"))],
)
async def list_policies(
    db: DB,
    scope: PolicyScope | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> AdminPolicyPage:
    """查询策略版本历史。"""
    return await admin_policies.list_versions(db, scope, limit, offset)


@router.post("", response_model=AdminPolicyVersion, status_code=201)
async def publish_policy(
    request: PolicyPublishRequest,
    db: DB,
    actor: User = Depends(require_permission("admin.policies:write")),
) -> AdminPolicyVersion:
    """发布有真实作用域归属的新版本。"""
    return await admin_policies.publish_version(db, actor, request)
