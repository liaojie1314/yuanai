import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import decode_token
from app.models.user import User
from app.services import auth_service
from app.services.governance.mfa_service import admin_role_required_mfa
from app.services.governance.rbac_service import PERMISSIONS, has_permission

security = HTTPBearer()


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    token = credentials.credentials
    try:
        payload = decode_token(token)
        if payload.get("type") != "access":
            raise ValueError("Wrong token type")
        user_id = uuid.UUID(str(payload["sub"]))
    except (ValueError, KeyError) as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_TOKEN_INVALID", "message": "Token 无效"},
        ) from e

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_TOKEN_INVALID", "message": "用户不存在"},
        )
    try:
        auth_service.validate_session(user, payload)
    except auth_service.AuthError as error:
        raise HTTPException(
            error.status_code, {"code": error.code, "message": str(error)}
        ) from error
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
DB = Annotated[AsyncSession, Depends(get_db)]


async def require_storage_write(user: User, db: AsyncSession) -> None:
    """仅上传入口在写对象前调用，避免注销越过已认证的在途上传。"""
    from app.services.governance.data_deletion import DataRightsError
    from app.services.governance.data_rights import lock_storage_write

    try:
        await lock_storage_write(db, user)
    except DataRightsError as error:
        raise HTTPException(
            error.status_code, {"code": error.code, "message": "账户不可写入"}
        ) from error


async def get_mfa_enrollment_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
    db: DB,
    request: Request,
) -> User:
    """绑定入口允许受限首次绑定令牌；普通会话仍经完整认证边界。"""
    action = "auth.mfa.setup" if request.url.path.endswith("/setup") else "auth.mfa.enabled"
    try:
        return await auth_service.resolve_mfa_user(
            credentials.credentials, db, enrollment=True, audit_action=action
        )
    except auth_service.AuthError as error:
        raise HTTPException(
            error.status_code, {"code": error.code, "message": str(error)}
        ) from error


MfaEnrollmentUser = Annotated[User, Depends(get_mfa_enrollment_user)]

# 租户上下文三元组：(tenant_id, user_id, role)，由 get_current_user 派生。
# service 层签名显式接收它，写入路径统一从这里取 tenant_id。
TenantCtx = tuple[uuid.UUID, uuid.UUID, str]


async def get_tenant_ctx(current_user: CurrentUser) -> TenantCtx:
    """从当前用户派生租户上下文；账户尚未绑定租户时按未认证拒绝。"""

    if current_user.tenant_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_TENANT_UNBOUND", "message": "账户尚未绑定租户"},
        )
    return (current_user.tenant_id, current_user.id, current_user.role)


TenantContext = Annotated[TenantCtx, Depends(get_tenant_ctx)]


def require_permission(perm: str) -> Callable[[User], Awaitable[User]]:
    """生成校验单个权限点的 FastAPI 依赖工厂。

    权限点必须在 ``PERMISSIONS`` 全集内，否则工厂阶段直接抛 ``ValueError``，
    让拼写错误在启动时暴露而不是静默 403。判定走 ``has_permission``，
    未授权统一返回 403 ``GOV_PERMISSION_DENIED``。

    用法::

        router = APIRouter(
            dependencies=[Depends(require_permission("admin.runs:read"))],
        )
    """

    if perm not in PERMISSIONS:
        raise ValueError(f"未知权限点: {perm}")

    async def _check(current_user: CurrentUser) -> User:
        if not has_permission(current_user.role, perm):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "GOV_PERMISSION_DENIED", "message": "没有执行该操作的权限"},
            )
        # 管理员角色强制 MFA：未绑定者一切 admin 权限点 403，引导先完成绑定
        if admin_role_required_mfa(current_user.role) and not current_user.mfa_enabled:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "MFA_ENROLLMENT_REQUIRED",
                    "message": "管理员操作前须先在设置中绑定 MFA",
                },
            )
        return current_user

    return _check
