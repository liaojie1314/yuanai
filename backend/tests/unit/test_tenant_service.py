"""租户治理服务与租户上下文依赖的行为契约。"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_tenant_ctx
from app.core.config import settings
from app.models.tenant import TenantKind
from app.models.user import User
from app.services.governance.tenant_service import (
    ROLES,
    ensure_personal_tenant,
    ensure_platform_admin,
    validate_role,
)

_HEX_DIGITS = set("0123456789abcdef")


def _build_user() -> User:
    """构造一个未提交的测试用户，邮箱与用户名随机避免唯一约束冲突。"""

    suffix = uuid.uuid4().hex[:12]
    return User(
        email=f"{suffix}@example.com",
        username=f"u{suffix}",
        hashed_password="x",
    )


@pytest.mark.parametrize("role", ROLES)
def test_validate_role_accepts_whitelisted(role: str) -> None:
    """白名单内 7 个角色全部放行且原样返回。"""

    assert validate_role(role) == role


def test_validate_role_rejects_unknown_value() -> None:
    """白名单外的角色值必须被拒绝。"""

    with pytest.raises(ValueError):
        validate_role("super_admin")


async def test_ensure_personal_tenant_is_idempotent(db: AsyncSession) -> None:
    """重复调用只建一个租户，且用户始终绑定到同一租户。"""

    user = _build_user()
    db.add(user)
    await db.flush()

    first = await ensure_personal_tenant(db, user)
    await db.commit()

    assert first.kind is TenantKind.personal
    assert first.name == f"personal:{user.username}"
    assert user.tenant_id == first.id

    second = await ensure_personal_tenant(db, user)
    await db.commit()

    assert second.id == first.id
    assert second.namespace == first.namespace


async def test_personal_tenant_namespace_is_32_hex_and_unique(db: AsyncSession) -> None:
    """namespace 是 32 位小写十六进制，且不同用户的租户互不相同。"""

    user_a = _build_user()
    user_b = _build_user()
    db.add_all([user_a, user_b])
    await db.flush()

    tenant_a = await ensure_personal_tenant(db, user_a)
    tenant_b = await ensure_personal_tenant(db, user_b)
    await db.commit()

    for namespace in (tenant_a.namespace, tenant_b.namespace):
        assert len(namespace) == 32
        assert set(namespace) <= _HEX_DIGITS
    assert tenant_a.namespace != tenant_b.namespace


async def test_ensure_platform_admin_grants_role_from_whitelist(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """id 在 platform_admin_user_ids 白名单中的用户被授予 platform_admin。"""

    user = _build_user()
    db.add(user)
    await db.flush()
    monkeypatch.setattr(settings, "platform_admin_user_ids", str(user.id))

    await ensure_platform_admin(db, user)
    await db.commit()

    assert user.role == "platform_admin"


async def test_ensure_platform_admin_leaves_role_when_not_whitelisted(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """白名单未命中时不改动现有角色。"""

    user = _build_user()
    db.add(user)
    await db.flush()
    monkeypatch.setattr(settings, "platform_admin_user_ids", "")

    await ensure_platform_admin(db, user)
    await db.commit()

    assert user.role == "user"


async def test_get_tenant_ctx_returns_triple(db: AsyncSession) -> None:
    """租户上下文 = (tenant_id, user_id, role)。"""

    user = _build_user()
    db.add(user)
    await db.flush()
    tenant = await ensure_personal_tenant(db, user)
    await db.commit()
    await db.refresh(user)

    ctx = await get_tenant_ctx(user)

    assert ctx == (tenant.id, user.id, "user")


async def test_get_tenant_ctx_rejects_user_without_tenant(db: AsyncSession) -> None:
    """尚未绑定租户的账户不能派生租户上下文。"""

    user = _build_user()
    db.add(user)
    await db.flush()

    with pytest.raises(HTTPException):
        await get_tenant_ctx(user)
