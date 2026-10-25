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


def create_access_token(subject: str) -> str:
    issued_at = datetime.now(UTC)
    expire = issued_at + timedelta(minutes=settings.access_token_expire_minutes)
    return str(
        jwt.encode(
            {
                "sub": subject,
                "exp": expire,
                "type": "access",
                "session_issued_at": issued_at.timestamp(),
            },
            settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
        )
    )


def create_mfa_token(subject: str) -> str:
    """两步登录质询令牌：5 分钟有效，只能换正式 token，不构成会话。"""
    issued_at = datetime.now(UTC)
    expire = issued_at + timedelta(minutes=5)
    return str(
        jwt.encode(
            {"sub": subject, "exp": expire, "iat": issued_at, "type": "mfa"},
            settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
        )
    )


def create_refresh_token(subject: str) -> str:
    expire = datetime.now(UTC) + timedelta(days=settings.refresh_token_expire_days)
    return str(
        jwt.encode(
            {"sub": subject, "exp": expire, "jti": uuid4().hex, "type": "refresh"},
            settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
        )
    )


def decode_token(token: str) -> dict[str, Any]:
    try:
        payload: dict[str, Any] = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )
    except JWTError as e:
        raise ValueError("Invalid token") from e
    return payload
