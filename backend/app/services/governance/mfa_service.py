"""TOTP MFA：绑定、两步登录质询、恢复码与防重放（phase-8 §9.2）。

密钥只以 TenantSecretStore 密文落库（users.mfa_secret_ref），任何表不存明文；
恢复码以 bcrypt 哈希同样入密文库，明文只在启用成功时返回一次。
管理员角色（operator/security_admin/platform_admin）登录强制两步。
"""

from __future__ import annotations

import hashlib
import secrets
import time

import pyotp
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis_client
from app.core.security import hash_password, verify_password
from app.models.user import User
from app.services.secret_store import TenantSecretStore

MFA_SECRET_REF_PREFIX = "gov/mfa/secret"
MFA_RECOVERY_REF_PREFIX = "gov/mfa/recovery"
# 防重放：记录上次接受的时间片（30s 一片），同片及更早的码拒绝
_REPLAY_KEY = "gov:mfa:{user_id}:counter"
_ISSUER = "YuanAI"


class MfaError(ValueError):
    """MFA 流程错误；code 取 MFA_REQUIRED / MFA_CODE_INVALID / MFA_REPLAY / MFA_NOT_ENROLLED。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def admin_role_required_mfa(role: str) -> bool:
    """管理员角色登录强制 MFA（spec §5.1 角色集）。"""

    return role in {"operator", "security_admin", "platform_admin"}


async def _store(user: User) -> TenantSecretStore:  # noqa: ARG001
    return TenantSecretStore()


async def begin_enrollment(db: AsyncSession, user: User) -> tuple[str, str]:
    """生成新 TOTP 密钥（未启用态），返回 (secret, otpauth URI)。

    密钥立即密文落库但 mfa_enabled 保持 False，直到 verify_and_enable 成功；
    重复调用覆盖旧密钥（未完成的两步绑定可重开）。
    """

    secret = pyotp.random_base32()
    store = await _store(user)
    ref = await store.put(user.id, f"{MFA_SECRET_REF_PREFIX}:{secret}")
    if user.mfa_secret_ref:
        try:
            await store.delete(user.id, user.mfa_secret_ref)
        except Exception:  # noqa: BLE001 - 旧引用清理失败不阻断新绑定
            pass
    user.mfa_secret_ref = ref
    await db.commit()
    uri = pyotp.totp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=_ISSUER)
    return secret, uri


async def _load_secret(user: User) -> str | None:
    """从密文库读回 TOTP 密钥；值形如 ``gov/mfa/secret:<base32>``（ref 本身无该前缀）。"""

    if not user.mfa_secret_ref:
        return None
    value = await (await _store(user)).get(user.id, user.mfa_secret_ref)
    if value is None or not value.startswith(f"{MFA_SECRET_REF_PREFIX}:"):
        return None
    return value[len(MFA_SECRET_REF_PREFIX) + 1 :]


async def verify_and_enable(db: AsyncSession, user: User, code: str) -> list[str]:
    """校验首码并启用 MFA，发放 10 条一次性恢复码（明文仅此一次返回）。"""

    secret = await _load_secret(user)
    if secret is None:
        raise MfaError("MFA_NOT_ENROLLED", "先调用 setup 生成密钥")
    if not pyotp.TOTP(secret).verify(code, valid_window=1):
        raise MfaError("MFA_CODE_INVALID", "验证码错误")
    user.mfa_enabled = True
    recovery = [secrets.token_hex(4) for _ in range(10)]
    store = await _store(user)
    hashed = "\n".join(hash_password(item) for item in recovery)
    if user.mfa_recovery_ref:
        try:
            await store.delete(user.id, user.mfa_recovery_ref)
        except Exception:  # noqa: BLE001
            pass
    user.mfa_recovery_ref = await store.put(user.id, f"{MFA_RECOVERY_REF_PREFIX}:{hashed}")
    await db.commit()
    return recovery


async def disable(db: AsyncSession, user: User, code: str) -> None:
    """校验有效 TOTP 码后关闭 MFA 并清理密文。"""

    if not user.mfa_enabled:
        return
    secret = await _load_secret(user)
    if secret is None or not pyotp.TOTP(secret).verify(code, valid_window=1):
        raise MfaError("MFA_CODE_INVALID", "验证码错误")
    store = await _store(user)
    for ref in (user.mfa_secret_ref, getattr(user, "mfa_recovery_ref", None)):
        if ref:
            try:
                await store.delete(user.id, ref)
            except Exception:  # noqa: BLE001
                pass
    user.mfa_enabled = False
    user.mfa_secret_ref = None
    user.mfa_recovery_ref = None
    await db.commit()


async def _consume_timestep(user: User, timestep: int) -> bool:
    """防重放：接受严格更新的时间片；Redis 不可用时放行（可用性优先）。"""

    key = _REPLAY_KEY.format(user_id=user.id)
    try:
        last = await redis_client.get(key)
        if last is not None and int(last) >= timestep:
            return False
        await redis_client.set(key, timestep)
    except Exception:  # noqa: BLE001 - Redis 故障不锁死登录
        return True
    return True


async def challenge(db: AsyncSession, user: User, code: str) -> None:
    """两步登录质询：接受 TOTP 码或一次性恢复码；同/旧时间片拒绝。"""

    secret = await _load_secret(user)
    if secret is not None and pyotp.TOTP(secret).verify(code, valid_window=1):
        timestep = int(time.time() // 30)  # pyotp 默认 30s 一片
        if not await _consume_timestep(user, timestep):
            raise MfaError("MFA_REPLAY", "验证码已被使用，请用新码")
        return
    if await _consume_recovery(db, user, code):
        return
    raise MfaError("MFA_CODE_INVALID", "验证码或恢复码错误")


async def _consume_recovery(db: AsyncSession, user: User, code: str) -> bool:
    """恢复码一次性消费：命中的哈希行从密文记录中移除。"""

    ref = user.mfa_recovery_ref
    if not ref:
        return False
    store = await _store(user)
    value = await store.get(user.id, ref)
    if value is None or not value.startswith(f"{MFA_RECOVERY_REF_PREFIX}:"):
        return False
    payload = value[len(MFA_RECOVERY_REF_PREFIX) + 1 :]
    lines = payload.split("\n")
    remaining = [line for line in lines if not verify_password(code, line)]
    if len(remaining) == len(lines):
        return False
    await store.delete(user.id, ref)
    user.mfa_recovery_ref = await store.put(
        user.id, f"{MFA_RECOVERY_REF_PREFIX}:{chr(10).join(remaining)}"
    )
    await db.commit()
    return True


def code_fingerprint(code: str) -> str:
    """日志/审计用的码指纹（不回显明文）。"""

    return hashlib.sha256(code.encode()).hexdigest()[:12]


__all__ = [
    "MfaError",
    "admin_role_required_mfa",
    "begin_enrollment",
    "challenge",
    "code_fingerprint",
    "disable",
    "verify_and_enable",
]
