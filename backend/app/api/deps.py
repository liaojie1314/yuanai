import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import decode_token
from app.models.user import User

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
