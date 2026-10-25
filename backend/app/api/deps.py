import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import decode_token
from app.models.user import User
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
    # 运营停用的账户立即失效：即使 access token 未过期也拒绝（spec §5.1）
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_ACCOUNT_DISABLED", "message": "账户已被停用"},
        )
    session_issued_at = payload.get("session_issued_at")
    if user.password_changed_at and (
        not isinstance(session_issued_at, (int, float))
        or isinstance(session_issued_at, bool)
        or session_issued_at < user.password_changed_at.timestamp()
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_TOKEN_REVOKED", "message": "登录状态已失效，请重新登录"},
        )
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
DB = Annotated[AsyncSession, Depends(get_db)]

# 租户上下文三元组：(tenant_id, user_id, role)，由 get_current_user 派生（spec §4.3）。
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
    """生成校验单个权限点的 FastAPI 依赖工厂（spec §5.1）。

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
