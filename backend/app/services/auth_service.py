import hmac
import math
import uuid
from datetime import UTC, datetime
from typing import NoReturn

from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import redis_client
from app.core.security import (
    create_access_token,
    create_mfa_token,
    create_refresh_token,
    decode_token,
    hash_password,
    mfa_binding,
    verify_password,
)
from app.models.conversation import Conversation
from app.models.file import File
from app.models.message import Message, MessageRole
from app.models.user import User
from app.schemas.auth import (
    AuthResponse,
    AuthResult,
    MfaRequiredResponse,
    RegisterRequest,
    ResetPasswordRequest,
    UserResponse,
    UserStatsResponse,
)
from app.services import verify_code_service
from app.services.governance import audit_service, mfa_service
from app.services.governance.tenant_service import (
    ensure_personal_tenant,
    ensure_platform_admin,
)


class AuthError(ValueError):
    """认证拒绝或安全服务故障，对路由提供稳定错误码。"""

    def __init__(self, code: str, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def validate_session(user: User, payload: dict[str, object], *, require_mfa: bool = True) -> None:
    """根据当前账户校验会话，角色提升与重新绑定不能沿用旧会话证明。"""
    if not user.is_active:
        raise AuthError("AUTH_ACCOUNT_DISABLED", "账户已被停用")
    issued_at = payload.get("session_issued_at")
    if user.password_changed_at and (
        not isinstance(issued_at, (int, float))
        or isinstance(issued_at, bool)
        or not math.isfinite(issued_at)
        or issued_at < user.password_changed_at.timestamp()
    ):
        raise AuthError("AUTH_TOKEN_REVOKED", "登录状态已失效，请重新登录")
    if not require_mfa:
        return
    if mfa_service.admin_role_required_mfa(user.role) and not user.mfa_enabled:
        raise AuthError("MFA_ENROLLMENT_REQUIRED", "请重新登录并完成管理员两步验证绑定", 403)
    if user.mfa_enabled:
        proof = payload.get("mfa")
        if (
            not user.mfa_secret_ref
            or not isinstance(proof, str)
            or not hmac.compare_digest(proof, mfa_binding(user.mfa_secret_ref))
        ):
            raise AuthError("MFA_REQUIRED", "请重新登录并完成两步验证")


async def _reject_auth(
    db: AsyncSession, action: str, error: AuthError, user: User | None = None
) -> NoReturn:
    """认证拒绝先落审计，随后抛出供调用者渲染的结构化错误。"""
    await audit_service.record(
        db,
        action=action,
        actor=user,
        resource_type="session",
        resource_id=str(user.id) if user else "unknown",
        outcome="failure",
        detail={"reason": error.code},
    )
    await db.commit()
    raise error


async def register(req: RegisterRequest, db: AsyncSession) -> AuthResult:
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


async def login(email: str, password: str, db: AsyncSession) -> AuthResult:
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
    return await build_auth_response(user, db)


async def refresh_token(token: str, db: AsyncSession) -> str:
    """用 refresh token 换取新的 access token。

    传入 db 时记录审计事件（成功与失败都记，actor 未知以 None 落链）。
    """
    try:
        payload = decode_token(token)
        if payload.get("type") != "refresh":
            raise ValueError("Invalid token type")
        user_id = uuid.UUID(str(payload["sub"]))
    except (ValueError, KeyError, TypeError):
        await _reject_auth(db, "auth.refresh", AuthError("AUTH_TOKEN_INVALID", "刷新令牌无效"))
    user = await db.get(User, user_id)
    if user is None:
        await _reject_auth(db, "auth.refresh", AuthError("AUTH_TOKEN_INVALID", "用户不存在"))
    await ensure_platform_admin(db, user)
    try:
        validate_session(user, payload)
    except AuthError as error:
        await _reject_auth(db, "auth.refresh", error, user)
    session_id = payload.get("jti")
    key = (
        _refresh_session_key(str(user_id), session_id)
        if isinstance(session_id, str)
        else _legacy_refresh_key(str(user_id))
    )
    try:
        stored = await redis_client.get(key)
    except RedisError:
        await _reject_auth(
            db,
            "auth.refresh",
            AuthError("AUTH_SESSION_UNAVAILABLE", "登录服务暂不可用，请稍后重试", 503),
            user,
        )
    if stored != token:
        await _reject_auth(
            db, "auth.refresh", AuthError("AUTH_TOKEN_REVOKED", "登录状态已失效，请重新登录"), user
        )
    await audit_service.record(
        db, action="auth.refresh", actor=user, resource_type="session", resource_id=str(user_id)
    )
    await db.commit()
    proof = payload.get("mfa")
    issued_at = payload.get("session_issued_at")
    return create_access_token(
        str(user_id),
        mfa=proof if isinstance(proof, str) else None,
        session_issued_at=float(issued_at)
        if isinstance(issued_at, (int, float))
        and not isinstance(issued_at, bool)
        and math.isfinite(issued_at)
        else None,
    )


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
    user: User, db: AsyncSession, *, audit_action: str = "auth.login", mfa_proof: str | None = None
) -> AuthResult:
    """构建 AuthResponse 并将当前登录会话的 refresh token 存入 Redis。

    注册、登录、OAuth 回调、Google 原生、扫码兑换等所有发 token 的成功路径
    都汇聚到这里，借此统一做治理收口：personal 租户懒建（幂等，存量用户在
    下次登录时自动补齐）、平台管理员白名单授予与认证事件审计。
    """
    if not user.is_active:
        await _reject_auth(
            db, audit_action, AuthError("AUTH_ACCOUNT_DISABLED", "账户已被停用"), user
        )
    await ensure_personal_tenant(db, user)
    await ensure_platform_admin(db, user)
    required = user.mfa_enabled or mfa_service.admin_role_required_mfa(user.role)
    expected = (
        mfa_binding(user.mfa_secret_ref) if user.mfa_enabled and user.mfa_secret_ref else None
    )
    if required and (
        expected is None or mfa_proof is None or not hmac.compare_digest(expected, mfa_proof)
    ):
        enrollment = not user.mfa_enabled
        await audit_service.record(
            db,
            action=f"{audit_action}.mfa_pending",
            actor=user,
            resource_type="user",
            resource_id=str(user.id),
            detail={"enrollment": enrollment},
        )
        await db.commit()
        return MfaRequiredResponse(
            mfa_token=create_mfa_token(str(user.id), enrollment=enrollment, mfa=expected),
            enrollment_required=enrollment,
        )

    token = create_refresh_token(str(user.id), mfa=expected)
    issued_at = decode_token(token)["session_issued_at"]
    access_token = create_access_token(str(user.id), mfa=expected, session_issued_at=issued_at)
    session_id = decode_token(token).get("jti")
    if not isinstance(session_id, str):
        raise RuntimeError("Refresh token missing session id")

    try:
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
    except (RedisError, SQLAlchemyError):
        # 尚未交付的绑定与成功审计必须一起回滚，再撤销预置的刷新会话。
        await db.rollback()
        await db.refresh(user)
        try:
            await redis_client.delete(_refresh_session_key(str(user.id), session_id))
        except RedisError:
            pass
        await _reject_auth(
            db,
            audit_action,
            AuthError("AUTH_SESSION_UNAVAILABLE", "登录服务暂不可用，请稍后重试", 503),
            user,
        )

    return AuthResponse(
        access_token=access_token,
        refresh_token=token,
        user=UserResponse.model_validate(user),
    )


async def resolve_mfa_user(
    token: str,
    db: AsyncSession,
    *,
    enrollment: bool = False,
    audit_action: str = "auth.mfa.challenge",
) -> User:
    """验证短时凭据的用途、有效期、身份、账户状态与当前绑定。"""
    try:
        payload = decode_token(token)
        expiry = payload.get("exp")
        if (
            payload.get("type") not in ({"mfa_enrollment", "access"} if enrollment else {"mfa"})
            or not isinstance(expiry, (int, float))
            or isinstance(expiry, bool)
            or not math.isfinite(expiry)
        ):
            raise ValueError("Invalid MFA token")
        user_id = uuid.UUID(str(payload["sub"]))
    except (ValueError, KeyError, TypeError):
        await _reject_auth(
            db,
            audit_action,
            AuthError("MFA_TOKEN_INVALID", "安全验证已过期或无效，请重新登录"),
        )
    user = await db.get(User, user_id)
    if user is None:
        await _reject_auth(
            db,
            audit_action,
            AuthError("MFA_TOKEN_INVALID", "安全验证已过期或无效，请重新登录"),
        )
    try:
        validate_session(user, payload, require_mfa=payload.get("type") == "access")
        if enrollment:
            if payload.get("type") == "mfa_enrollment" and user.mfa_enabled:
                raise AuthError("MFA_ALREADY_ENABLED", "两步验证已启用", 409)
        elif (
            not user.mfa_enabled
            or not user.mfa_secret_ref
            or payload.get("mfa") != mfa_binding(user.mfa_secret_ref)
        ):
            raise AuthError("MFA_TOKEN_INVALID", "安全验证已失效，请重新登录")
    except AuthError as error:
        await _reject_auth(db, audit_action, error, user)
    return user


async def complete_mfa_login(token: str, code: str, db: AsyncSession) -> AuthResponse:
    """消费 TOTP 或恢复码后签发绑定当前 MFA 的正式会话。"""
    user = await resolve_mfa_user(token, db)
    await mfa_service.challenge(db, user, code)
    response = await build_auth_response(
        user, db, audit_action="auth.login.mfa", mfa_proof=mfa_binding(user.mfa_secret_ref or "")
    )
    if not isinstance(response, AuthResponse):
        raise AuthError("MFA_TOKEN_INVALID", "安全验证已失效，请重新登录")
    return response


async def complete_mfa_enrollment(
    user: User, code: str, db: AsyncSession
) -> tuple[list[str], AuthResponse]:
    """首次绑定完成后返回一次性恢复码和已证明的普通会话。"""
    old_ref = user.mfa_recovery_ref
    codes = await mfa_service.verify_and_enable(db, user, code, commit=False)
    prepared_ref = user.mfa_recovery_ref
    try:
        response = await build_auth_response(
            user,
            db,
            audit_action="auth.login.mfa",
            mfa_proof=mfa_binding(user.mfa_secret_ref or ""),
        )
    except AuthError as error:
        if prepared_ref != user.mfa_recovery_ref:
            await mfa_service._cleanup(user, prepared_ref)
        await _reject_auth(db, "auth.mfa.enabled", error, user)
    if not isinstance(response, AuthResponse):
        raise AuthError("MFA_TOKEN_INVALID", "安全验证已失效，请重新登录")
    await mfa_service._cleanup(user, old_ref)
    return codes, response


def _refresh_session_key(user_id: str, session_id: str) -> str:
    return f"refresh:{user_id}:{session_id}"


async def _revoke_refresh_sessions(user_id: uuid.UUID) -> None:
    keys = [_legacy_refresh_key(str(user_id))]
    keys.extend([key async for key in redis_client.scan_iter(match=f"refresh:{user_id}:*")])
    await redis_client.delete(*keys)


def _legacy_refresh_key(user_id: str) -> str:
    return f"refresh:{user_id}"
