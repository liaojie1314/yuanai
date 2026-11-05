import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import redis_client
from app.core.security import (
    create_access_token,
    create_mfa_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.conversation import Conversation
from app.models.file import File
from app.models.message import Message, MessageRole
from app.models.user import User
from app.schemas.auth import (
    AuthResponse,
    RegisterRequest,
    ResetPasswordRequest,
    UserResponse,
    UserStatsResponse,
)
from app.services import verify_code_service
from app.services.governance import audit_service
from app.services.governance.tenant_service import (
    ensure_personal_tenant,
    ensure_platform_admin,
)


async def register(req: RegisterRequest, db: AsyncSession) -> AuthResponse:
    """注册新用户，先校验邮箱验证码，再检查邮箱/用户名唯一性。

    Raises:
        VerifyCodeError: 验证码错误或已过期
        ValueError("EMAIL_OR_USERNAME_EXISTS"): 唯一性冲突
    """
    # 先校验验证码；失败时不写库
    await verify_code_service.verify_code(req.email, req.verify_code, scene="register")

    existing = await db.execute(
        select(User).where((User.email == req.email) | (User.username == req.username))
    )
    if existing.scalar_one_or_none():
        raise ValueError("EMAIL_OR_USERNAME_EXISTS")

    user = User(
        email=req.email,
        username=req.username,
        hashed_password=hash_password(req.password),
    )
    db.add(user)
    await ensure_personal_tenant(db, user)
    await db.commit()
    await db.refresh(user)
    return await build_auth_response(user, db, audit_action="auth.register")


async def login(email: str, password: str, db: AsyncSession) -> AuthResponse | dict[str, object]:
    """邮箱 + 密码登录；已启用 MFA 时返回两步质询所需字段而非 token 对。

    纯 GitHub 注册的用户 hashed_password 为空，此时视为凭据无效 —
    请通过 GitHub 登录 → /me/password 场景补设本地密码。
    """
    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if not user or not user.hashed_password or not verify_password(password, user.hashed_password):
        await audit_service.record(
            db,
            action="auth.login",
            actor=user if user is not None and user.hashed_password else None,
            tenant_id=user.tenant_id if user is not None else None,
            resource_type="user",
            resource_id=str(user.id) if user is not None else "unknown",
            outcome="failure",
            detail={"reason": "INVALID_CREDENTIALS"},
        )
        await db.commit()
        raise ValueError("INVALID_CREDENTIALS")
    # 已启用 MFA 的用户（含全部管理员角色）密码通过后不发 JWT，走两步质询
    if user.mfa_enabled:
        await audit_service.record(
            db,
            action="auth.login.mfa_pending",
            actor=user,
            tenant_id=user.tenant_id,
            resource_type="user",
            resource_id=str(user.id),
            outcome="success",
            detail={"method": "password"},
        )
        await db.commit()
        return {"mfaRequired": True, "mfaToken": create_mfa_token(str(user.id))}
    return await build_auth_response(user, db)


async def refresh_token(token: str, db: AsyncSession | None = None) -> str:
    """用 refresh token 换取新的 access token。

    传入 db 时记录审计事件（成功与失败都记，actor 未知以 None 落链）。
    """
    payload = decode_token(token)
    if payload.get("type") != "refresh":
        raise ValueError("Invalid token type")

    user_id = payload["sub"]
    session_id = payload.get("jti")
    key = (
        _refresh_session_key(str(user_id), session_id)
        if isinstance(session_id, str)
        else _legacy_refresh_key(str(user_id))
    )
    stored = await redis_client.get(key)
    if stored != token:
        if db is not None:
            await audit_service.record(
                db,
                action="auth.refresh",
                resource_type="session",
                resource_id=str(user_id),
                outcome="failure",
                detail={"reason": "REFRESH_TOKEN_REVOKED"},
            )
            await db.commit()
        raise ValueError("Refresh token revoked")

    if db is not None:
        await audit_service.record(
            db,
            action="auth.refresh",
            resource_type="session",
            resource_id=str(user_id),
            outcome="success",
        )
        await db.commit()
    return create_access_token(str(user_id))


async def logout(user_id: uuid.UUID, db: AsyncSession | None = None) -> None:
    """撤销该用户在所有设备上的 refresh token，并记录审计。"""
    await _revoke_refresh_sessions(user_id)
    if db is not None:
        await audit_service.record(
            db,
            action="auth.logout",
            resource_type="user",
            resource_id=str(user_id),
            outcome="success",
        )
        await db.commit()


async def get_stats(user_id: uuid.UUID, db: AsyncSession) -> UserStatsResponse:
    """获取用户使用统计：对话数、消耗 token 总量、上传文件数。"""
    conv_count_row = await db.execute(
        select(func.count()).select_from(Conversation).where(Conversation.user_id == user_id)
    )
    conversation_count = conv_count_row.scalar_one()

    token_row = await db.execute(
        select(func.coalesce(func.sum(Message.tokens_used), 0))
        .join(Conversation, Message.conv_id == Conversation.id)
        .where(Conversation.user_id == user_id, Message.role == MessageRole.assistant)
    )
    total_tokens = token_row.scalar_one() or 0

    file_count_row = await db.execute(
        select(func.count()).select_from(File).where(File.user_id == user_id)
    )
    file_count = file_count_row.scalar_one()

    return UserStatsResponse(
        conversation_count=conversation_count,
        total_tokens=int(total_tokens),
        file_count=file_count,
    )


async def change_password(
    user: User, old_password: str, new_password: str, db: AsyncSession
) -> None:
    """验证旧密码后更新为新密码。

    纯 OAuth 用户 hashed_password 为空 → 视为旧密码错误，
    引导用户走 /reset-password 邮箱验证码流程补设密码。
    """
    if not user.hashed_password or not verify_password(old_password, user.hashed_password):
        raise ValueError("OLD_PASSWORD_WRONG")
    user.hashed_password = hash_password(new_password)
    await _revoke_sessions_after_password_change(user, db)


async def reset_password(req: ResetPasswordRequest, db: AsyncSession) -> None:
    """通过邮箱验证码重置密码。

    Raises:
        VerifyCodeError: 验证码错误或已过期
        ValueError("EMAIL_NOT_FOUND"): 邮箱未注册
    """
    result = await db.execute(select(User).where(User.email == req.email))
    user = result.scalar_one_or_none()
    if not user:
        raise ValueError("EMAIL_NOT_FOUND")

    # 校验验证码（一次性，通过后立即删除）
    await verify_code_service.verify_code(req.email, req.verify_code, scene="reset_password")

    user.hashed_password = hash_password(req.new_password)
    await _revoke_sessions_after_password_change(user, db)


async def _revoke_sessions_after_password_change(user: User, db: AsyncSession) -> None:
    """持久化密码变更并撤销该用户在所有设备上的会话。"""
    user.password_changed_at = datetime.now(UTC)
    await db.commit()

    # access token 由 password_changed_at 拒绝，refresh token 则立即从 Redis 移除。
    await _revoke_refresh_sessions(user.id)


async def delete_account(user: User, db: AsyncSession) -> None:
    """永久删除账号及所有关联数据（CASCADE 处理关联表）。"""
    await db.delete(user)
    await db.commit()


async def build_auth_response(
    user: User, db: AsyncSession, *, audit_action: str = "auth.login"
) -> AuthResponse:
    """构建 AuthResponse 并将当前登录会话的 refresh token 存入 Redis。

    注册、登录、OAuth 回调、Google 原生、扫码兑换等所有发 token 的成功路径
    都汇聚到这里，借此统一做治理收口：personal 租户懒建（幂等，存量用户在
    下次登录时自动补齐）、平台管理员白名单授予与认证事件审计。
    """
    await ensure_personal_tenant(db, user)
    await ensure_platform_admin(db, user)
    await db.commit()

    access_token = create_access_token(str(user.id))
    token = create_refresh_token(str(user.id))
    session_id = decode_token(token).get("jti")
    if not isinstance(session_id, str):
        raise RuntimeError("Refresh token missing session id")

    await redis_client.setex(
        _refresh_session_key(str(user.id), session_id),
        settings.refresh_token_expire_days * 86400,
        token,
    )

    await audit_service.record(
        db,
        action=audit_action,
        actor=user,
        tenant_id=user.tenant_id,
        resource_type="user",
        resource_id=str(user.id),
        outcome="success",
        detail={"method": audit_action.rsplit(".", 1)[-1]},
    )
    await db.commit()

    return AuthResponse(
        access_token=access_token,
        refresh_token=token,
        user=UserResponse.model_validate(user),
    )


def _refresh_session_key(user_id: str, session_id: str) -> str:
    return f"refresh:{user_id}:{session_id}"


async def _revoke_refresh_sessions(user_id: uuid.UUID) -> None:
    keys = [_legacy_refresh_key(str(user_id))]
    keys.extend([key async for key in redis_client.scan_iter(match=f"refresh:{user_id}:*")])
    await redis_client.delete(*keys)


def _legacy_refresh_key(user_id: str) -> str:
    return f"refresh:{user_id}"
