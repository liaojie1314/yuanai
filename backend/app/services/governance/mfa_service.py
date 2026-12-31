"""TOTP 绑定、登录和严格二次认证；密钥与恢复码只在租户密文库保存。"""

from __future__ import annotations

import logging
import re
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pyotp
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis_client
from app.core.security import hash_password, mfa_binding, verify_password
from app.models.user import User
from app.services.governance import audit_service
from app.services.secret_store import SecretStoreUnavailableError, TenantSecretStore

MFA_SECRET_REF_PREFIX = "gov/mfa/secret"
MFA_RECOVERY_REF_PREFIX = "gov/mfa/recovery"
_REPLAY_KEY = "gov:mfa:{user_id}:counter"
_ISSUER = "YuanAI"
logger = logging.getLogger(__name__)
# 比较与写入必须在同一个 Redis 操作内；过期窗口长于全部有效邻片。
_CONSUME_COUNTER = """
local previous = redis.call('GET', KEYS[1])
if previous and tonumber(previous) >= tonumber(ARGV[1]) then return 0 end
redis.call('SET', KEYS[1], ARGV[1], 'EX', 120)
return 1
"""
# 每个用户、每种认证用途五分钟内最多十次，换质询令牌不能重置次数。
_COUNT_ATTEMPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], 300) end
return count
"""


class MfaError(ValueError):
    """带结构化错误码和 HTTP 状态的认证错误，不包含凭据内容。"""

    def __init__(self, code: str, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def admin_role_required_mfa(role: str) -> bool:
    """运营、安全和平台管理员必须先绑定并完成 MFA。"""
    return role in {"operator", "security_admin", "platform_admin"}


async def _store(user: User) -> TenantSecretStore:  # noqa: ARG001
    return TenantSecretStore()


async def _lock_user(db: AsyncSession, user: User) -> None:
    """串行化绑定与恢复码替换；弱化行锁以允许独立密文会话检查用户外键。"""
    await db.execute(
        select(User)
        .where(User.id == user.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if not user.is_active:
        raise MfaError("AUTH_ACCOUNT_DISABLED", "账户已被停用")


@asynccontextmanager
async def _audited(
    db: AsyncSession, user: User, action: str, *, commit: bool = True
) -> AsyncIterator[None]:
    """成功随操作提交，拒绝在抛异常前提交审计，避免请求回滚丢失拒绝证据。"""
    actor_id, tenant_id, role = user.id, user.tenant_id, user.role
    try:
        await _enforce_attempt(user, action)
        yield
    except (MfaError, SecretStoreUnavailableError, SQLAlchemyError) as cause:
        if isinstance(cause, MfaError):
            error = cause
        else:
            error = MfaError("MFA_SECRET_UNAVAILABLE", "安全凭据服务暂不可用，请稍后重试", 503)
            await db.rollback()
        await audit_service.record(
            db,
            action=action,
            actor_user_id=actor_id,
            actor_role=role,
            tenant_id=tenant_id,
            resource_type="user",
            resource_id=str(actor_id),
            outcome="failure",
            detail={"reason": error.code},
        )
        await db.commit()
        raise error from cause if error is not cause else None
    else:
        await audit_service.record(
            db,
            action=action,
            actor=user,
            resource_type="user",
            resource_id=str(user.id),
        )
        if commit:
            await db.commit()


async def _cleanup(user: User, *refs: str | None) -> None:
    """仅在新引用已提交后清旧密文；清理失败不损坏当前可用绑定。"""
    for ref in refs:
        if ref:
            try:
                await (await _store(user)).delete(user.id, ref)
            except (SecretStoreUnavailableError, SQLAlchemyError):
                logger.warning("MFA 旧密文清理失败")


async def begin_enrollment(db: AsyncSession, user: User) -> tuple[str, str]:
    """为尚未启用的用户生成密钥；已启用的绑定不能直接替换。"""
    async with _audited(db, user, "auth.mfa.setup"):
        await _lock_user(db, user)
        if user.mfa_enabled:
            raise MfaError("MFA_ALREADY_ENABLED", "两步验证已启用", 409)
        secret = pyotp.random_base32()
        old_ref = user.mfa_secret_ref
        ref = await (await _store(user)).put(user.id, f"{MFA_SECRET_REF_PREFIX}:{secret}")
        user.mfa_secret_ref = ref
    await _cleanup(user, old_ref)
    return secret, pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=_ISSUER)


async def _load_secret(user: User) -> str:
    """读取当前绑定密钥，缺失或损坏时拒绝降级。"""
    if not user.mfa_secret_ref:
        raise MfaError("MFA_NOT_ENROLLED", "请先绑定验证器", 409)
    value = await (await _store(user)).get(user.id, user.mfa_secret_ref)
    if value is None or not value.startswith(f"{MFA_SECRET_REF_PREFIX}:"):
        raise MfaError("MFA_SECRET_UNAVAILABLE", "安全凭据服务暂不可用，请稍后重试", 503)
    return value[len(MFA_SECRET_REF_PREFIX) + 1 :]


async def _consume_timestep(user: User, timestep: int) -> bool:
    """原子消费实际匹配片，拒绝同片和更旧片；Redis 故障时关闭认证入口。"""
    binding = mfa_binding(user.mfa_secret_ref) if user.mfa_secret_ref else "unbound"
    key = f"{_REPLAY_KEY.format(user_id=user.id)}:{binding}"
    try:
        result = await redis_client.eval(_CONSUME_COUNTER, 1, key, timestep)
    except RedisError as error:
        raise MfaError("MFA_GUARD_UNAVAILABLE", "安全验证服务暂不可用，请稍后重试", 503) from error
    return isinstance(result, int) and result == 1


async def _enforce_attempt(user: User, purpose: str) -> None:
    """原子限制用户在同一认证用途的尝试次数，安全缓存不可用时拒绝。"""
    key = f"{_REPLAY_KEY.format(user_id=user.id)}:attempt:{purpose}"
    try:
        count = await redis_client.eval(_COUNT_ATTEMPT, 1, key)
    except RedisError as error:
        raise MfaError("MFA_GUARD_UNAVAILABLE", "安全验证服务暂不可用，请稍后重试", 503) from error
    if not isinstance(count, int):
        raise MfaError("MFA_GUARD_UNAVAILABLE", "安全验证服务暂不可用，请稍后重试", 503)
    if count > 10:
        raise MfaError("MFA_THROTTLED", "安全验证尝试过多，请五分钟后重试", 429)


async def _verify_totp(user: User, code: str) -> None:
    """只接受六位 TOTP，按匹配片消费而非按请求到达片消费。"""
    if re.fullmatch(r"[0-9]{6}", code) is None:
        raise MfaError("MFA_CODE_INVALID", "请输入验证器中的六位验证码")
    secret = await _load_secret(user)
    totp = pyotp.TOTP(secret)
    current = int(time.time() // totp.interval)
    try:
        matched = next(
            (
                step
                for step in (current + 1, current, current - 1)
                if step >= 0 and pyotp.utils.strings_equal(totp.at(step * totp.interval), code)
            ),
            None,
        )
    except (ValueError, TypeError) as error:
        raise MfaError("MFA_SECRET_UNAVAILABLE", "验证器密钥不可用，请联系支持人员", 503) from error
    if matched is None:
        raise MfaError("MFA_CODE_INVALID", "验证码错误，请检查验证器时间")
    if not await _consume_timestep(user, matched):
        raise MfaError("MFA_REPLAY", "验证码已使用，请等待验证器生成新码")


async def verify_and_enable(
    db: AsyncSession, user: User, code: str, *, commit: bool = True
) -> list[str]:
    """验证首码并准备绑定；登录协调者可将会话准备纳入同一提交边界。"""
    async with _audited(db, user, "auth.mfa.enabled", commit=commit):
        await _lock_user(db, user)
        if user.mfa_enabled:
            raise MfaError("MFA_ALREADY_ENABLED", "两步验证已启用", 409)
        await _verify_totp(user, code)
        recovery = [secrets.token_hex(4) for _ in range(10)]
        hashed = "\n".join(hash_password(item) for item in recovery)
        old_ref = user.mfa_recovery_ref
        ref = await (await _store(user)).put(user.id, f"{MFA_RECOVERY_REF_PREFIX}:{hashed}")
        user.mfa_recovery_ref = ref
        user.mfa_enabled = True
    if commit:
        await _cleanup(user, old_ref)
    return recovery


async def disable(db: AsyncSession, user: User, code: str) -> None:
    """消费未使用的 TOTP 后禁用普通用户 MFA；管理员不可禁用。"""
    async with _audited(db, user, "auth.mfa.disabled"):
        await _lock_user(db, user)
        if admin_role_required_mfa(user.role):
            raise MfaError("MFA_REQUIRED", "管理员必须保留两步验证", 409)
        if not user.mfa_enabled:
            raise MfaError("MFA_NOT_ENROLLED", "两步验证未启用", 409)
        await _verify_totp(user, code)
        old_secret, old_recovery = user.mfa_secret_ref, user.mfa_recovery_ref
        user.mfa_enabled = False
        user.mfa_secret_ref = None
        user.mfa_recovery_ref = None
    await _cleanup(user, old_secret, old_recovery)


async def verify_totp(db: AsyncSession, user: User, code: str) -> None:
    """严格二次认证只允许 TOTP；成功审计由批准事务一起提交。"""
    async with _audited(db, user, "auth.mfa.totp", commit=False):
        await _lock_user(db, user)
        if not user.mfa_enabled:
            raise MfaError("MFA_NOT_ENROLLED", "请先启用两步验证", 409)
        await _verify_totp(user, code)


async def challenge(db: AsyncSession, user: User, code: str) -> None:
    """登录允许 TOTP 或恢复码；同一恢复码并发只能消费一次。"""
    old_ref: str | None = None
    async with _audited(db, user, "auth.mfa.challenge"):
        await _lock_user(db, user)
        if not user.mfa_enabled:
            raise MfaError("MFA_NOT_ENROLLED", "请先启用两步验证", 409)
        if re.fullmatch(r"[0-9a-fA-F]{8}", code):
            old_ref = await _consume_recovery(db, user, code.lower())
        else:
            await _verify_totp(user, code)
    await _cleanup(user, old_ref)


async def _consume_recovery(db: AsyncSession, user: User, code: str) -> str:
    """在已持有的用户行锁内先写新密文，再切引用；旧密文在提交后清理。"""
    ref = user.mfa_recovery_ref
    if not ref:
        raise MfaError("MFA_CODE_INVALID", "恢复码无效或已使用")
    store = await _store(user)
    value = await store.get(user.id, ref)
    if value is None or not value.startswith(f"{MFA_RECOVERY_REF_PREFIX}:"):
        raise MfaError("MFA_SECRET_UNAVAILABLE", "恢复码服务暂不可用，请稍后重试", 503)
    lines = value[len(MFA_RECOVERY_REF_PREFIX) + 1 :].splitlines()
    try:
        remaining = [line for line in lines if not verify_password(code, line)]
    except ValueError as error:
        raise MfaError("MFA_SECRET_UNAVAILABLE", "恢复码服务暂不可用，请稍后重试", 503) from error
    if len(remaining) == len(lines):
        raise MfaError("MFA_CODE_INVALID", "恢复码无效或已使用")
    user.mfa_recovery_ref = await store.put(
        user.id, f"{MFA_RECOVERY_REF_PREFIX}:{chr(10).join(remaining)}"
    )
    await db.flush()
    return ref
