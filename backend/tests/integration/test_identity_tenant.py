"""身份建号与个人租户归属在数据库非空约束下的回归契约。"""

import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import Select, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.tenant import Tenant, TenantKind
from app.models.user import User
from app.services import oauth_service
from app.services.governance.tenant_service import ensure_personal_tenant
from tests.conftest import TestSessionLocal


@pytest.fixture(autouse=True)
async def _require_non_null_tenant(db: AsyncSession) -> None:
    """显式施加迁移中的非空约束，避免 ORM 漂移掩盖建号失败。"""
    await db.execute(text("ALTER TABLE users ALTER COLUMN tenant_id SET NOT NULL"))
    await db.commit()


def test_user_tenant_mapping_is_non_null() -> None:
    """ORM 建表也必须拒绝持久化无租户用户。"""
    assert User.__table__.c.tenant_id.nullable is False


async def test_register_with_migrated_non_null_tenant(
    client: AsyncClient, db: AsyncSession
) -> None:
    """注册首次写入前必须已绑定租户。"""
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "identity-register@example.com",
            "username": "identityregister",
            "password": "Test1234!",
            "verify_code": "888888",
        },
    )
    assert response.status_code == 201, response.text
    user = await db.scalar(select(User).where(User.email == "identity-register@example.com"))
    assert user is not None
    tenant = await db.get(Tenant, user.tenant_id)
    assert tenant is not None
    assert tenant.name == f"personal:{user.id}"


@pytest.mark.parametrize("entry", ["github", "google", "google_native"])
async def test_oauth_creation_with_migrated_non_null_tenant(
    entry: str, client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """三类 OAuth 建号入口必须在首次写入前完成相同的租户绑定。"""
    profile = {
        "provider_id": "identity-provider",
        "email": "identity-oauth@example.com",
        "login": "identityoauth",
        "avatar_url": "",
    }
    monkeypatch.setattr(oauth_service, "_verify_state", AsyncMock(return_value="web"))
    if entry == "google_native":
        claims = {"sub": profile["provider_id"], "email": profile["email"], "email_verified": True}
        monkeypatch.setattr(oauth_service, "verify_google_id_token", AsyncMock(return_value=claims))
        response = await client.post("/api/v1/auth/google/native", json={"idToken": "a.b.c"})
        assert response.status_code == 200, response.text
    else:
        monkeypatch.setattr(settings, f"{entry}_client_id", "identity-client")
        monkeypatch.setattr(settings, f"{entry}_client_secret", "identity-secret")
        exchange = (
            "_exchange_code_for_token" if entry == "github" else "_exchange_google_code_for_token"
        )
        monkeypatch.setattr(oauth_service, exchange, AsyncMock(return_value="identity-token"))
        monkeypatch.setattr(
            oauth_service, f"_fetch_{entry}_profile", AsyncMock(return_value=profile)
        )
        response = await client.get(
            f"/api/v1/auth/{entry}/callback", params={"code": "identity", "state": "identity"}
        )
        assert response.status_code == 302, response.text
        assert "access_token=" in response.headers["location"]
    user = await db.scalar(select(User).where(User.email == profile["email"]))
    assert user is not None
    tenant = await db.get(Tenant, user.tenant_id)
    assert tenant is not None
    assert tenant.name == f"personal:{user.id}"


async def test_helper_binds_pending_user_before_autoflush(db: AsyncSession) -> None:
    """尚未分配 ID 的 pending 用户不能在租户查询时被提前插入。"""
    user = User(email="identity-pending@example.com", username="identitypending")
    db.add(user)
    tenant = await ensure_personal_tenant(db, user)
    await db.commit()
    assert user.id is not None
    assert user.tenant_id == tenant.id
    assert tenant.name == f"personal:{user.id}"


async def test_unbound_user_insert_is_rejected(db: AsyncSession) -> None:
    """绕过绑定的插入必须由数据库拒绝。"""
    db.add(User(email="identity-unbound@example.com", username="identityunbound"))
    with pytest.raises(IntegrityError):
        await db.commit()
    await db.rollback()


async def test_duplicate_identity_creation_rolls_back_extra_tenant(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """并发插入同一稳定身份时唯一约束拒绝重复，失败事务不遗留额外租户。"""
    user_id = uuid.uuid4()
    reads = 0
    both_read = asyncio.Event()

    async def create() -> uuid.UUID | None:
        async with TestSessionLocal() as session:
            original_scalar = session.scalar

            async def read_tenant(statement: Select[tuple[Tenant]]) -> Tenant | None:
                nonlocal reads
                tenant = await original_scalar(statement)
                assert tenant is None
                reads += 1
                if reads == 2:
                    both_read.set()
                await asyncio.wait_for(both_read.wait(), timeout=5)
                return tenant

            monkeypatch.setattr(session, "scalar", read_tenant)
            user = User(id=user_id, email="identity-race@example.com", username="identityrace")
            session.add(user)
            try:
                tenant = await ensure_personal_tenant(session, user)
                await session.commit()
                return tenant.id
            except IntegrityError:
                await session.rollback()
                return None

    results = await asyncio.gather(create(), create())
    assert results.count(None) == 1
    assert await db.scalar(select(func.count()).select_from(Tenant)) == 1
    user = await db.get(User, user_id)
    assert user is not None
    assert user.tenant_id in results
    assert (await ensure_personal_tenant(db, user)).id == user.tenant_id


@pytest.mark.parametrize("remove_original", [False, True])
async def test_personal_tenant_is_not_reused_by_display_name(
    remove_original: bool, client: AsyncClient, db: AsyncSession
) -> None:
    """改名与删号后重用显示名称都不能取得原账号的租户。"""
    original = User(id=uuid.uuid4(), email="identity-old@example.com", username="identityold")
    old_tenant = Tenant(
        id=uuid.uuid4(),
        name="personal:identityold",
        namespace=uuid.uuid4().hex,
        kind=TenantKind.personal,
    )
    original.tenant_id = old_tenant.id
    db.add_all([old_tenant, original])
    await db.commit()
    if remove_original:
        await db.delete(original)
    else:
        original.username = "identityrenamed"
    await db.commit()
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "identity-new@example.com",
            "username": "identityold",
            "password": "Test1234!",
            "verify_code": "888888",
        },
    )
    assert response.status_code == 201, response.text
    other = await db.scalar(select(User).where(User.email == "identity-new@example.com"))
    assert other is not None
    tenant = await db.get(Tenant, other.tenant_id)
    assert tenant is not None
    assert tenant.id != old_tenant.id
    assert tenant.namespace != old_tenant.namespace


async def test_existing_binding_survives_rename_and_oauth_link(db: AsyncSession) -> None:
    """存量用户名式租户在改名与 OAuth 关联后仍保留 ID、名称和命名空间。"""
    tenant = Tenant(
        id=uuid.uuid4(),
        name="personal:identitylegacy",
        namespace=uuid.uuid4().hex,
        kind=TenantKind.personal,
    )
    user = User(
        id=uuid.uuid4(),
        email="identity-legacy@example.com",
        username="identitylegacy",
        tenant_id=tenant.id,
    )
    db.add_all([tenant, user])
    await db.commit()
    original_binding = (tenant.id, tenant.name, tenant.namespace)
    user.username = "identityrenamed"
    await db.commit()
    bound = await ensure_personal_tenant(db, user)
    linked = await oauth_service._link_or_create_user(
        "github",
        {
            "provider_id": "identity-linked",
            "email": user.email,
            "login": "identitydifferent",
            "avatar_url": "",
        },
        db,
    )
    assert linked.id == user.id
    assert linked.tenant_id == original_binding[0]
    assert (bound.id, bound.name, bound.namespace) == original_binding


async def test_missing_bound_tenant_fails_closed(db: AsyncSession) -> None:
    """既有绑定行缺失时必须抛错，不能替换身份字段或写入新租户。"""
    user_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    user = User(
        id=user_id,
        tenant_id=tenant_id,
        email="identity-missing@example.com",
        username="identitymissing",
    )
    db.add(user)
    with pytest.raises(LookupError, match="租户不存在"):
        await ensure_personal_tenant(db, user)
    assert (user.id, user.tenant_id) == (user_id, tenant_id)
    with db.no_autoflush:
        assert await db.scalar(select(func.count()).select_from(Tenant)) == 0
    await db.rollback()
