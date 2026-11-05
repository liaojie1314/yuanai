import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import bcrypt
from jose import JWTError, jwt

from app.core.config import settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode(), hashed.encode())


def mfa_binding(secret_ref: str) -> str:
    """把当前绑定的密文引用变成会话证明，JWT 不公开原始引用。"""
    return hashlib.sha256(secret_ref.encode()).hexdigest()


def create_access_token(
    subject: str, *, mfa: str | None = None, session_issued_at: float | None = None
) -> str:
    """签发访问令牌；刷新时保留原会话时间与已验证的 MFA 绑定证明。"""
    issued_at = datetime.now(UTC)
    expire = issued_at + timedelta(minutes=settings.access_token_expire_minutes)
    return str(
        jwt.encode(
            {
                "sub": subject,
                "exp": expire,
                "type": "access",
                "session_issued_at": session_issued_at
                if session_issued_at is not None
                else issued_at.timestamp(),
                "mfa": mfa,
            },
            settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
        )
    )


def create_mfa_token(subject: str, *, enrollment: bool = False, mfa: str | None = None) -> str:
    """签发五分钟的质询或首次绑定令牌，不能访问普通业务接口。"""
    issued_at = datetime.now(UTC)
    expire = issued_at + timedelta(minutes=5)
    return str(
        jwt.encode(
            {
                "sub": subject,
                "exp": expire,
                "session_issued_at": issued_at.timestamp(),
                "type": "mfa_enrollment" if enrollment else "mfa",
                "mfa": mfa,
            },
            settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
        )
    )


def create_refresh_token(subject: str, *, mfa: str | None = None) -> str:
    """签发独立设备会话的刷新令牌，并保留 MFA 绑定证明。"""
    issued_at = datetime.now(UTC)
    expire = issued_at + timedelta(days=settings.refresh_token_expire_days)
    return str(
        jwt.encode(
            {
                "sub": subject,
                "exp": expire,
                "jti": uuid4().hex,
                "type": "refresh",
                "session_issued_at": issued_at.timestamp(),
                "mfa": mfa,
            },
            settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
        )
    )


def decode_token(token: str) -> dict[str, Any]:
    try:
        payload: dict[str, Any] = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )
    except (JWTError, ValueError, TypeError, OverflowError) as e:
        raise ValueError("Invalid token") from e
    return payload
