"""require_permission 依赖工厂与认证门禁的集成契约。

覆盖：admin 端点 403/放行、inactive 用户 401、四条发 token 路径的
personal 租户绑定接线（register / OAuth 回调 / 存量登录保留 /
platform_admin 白名单授予）。
"""

from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.models.user import User
from app.services import oauth_service
from app.services.governance.tenant_service import ensure_personal_tenant

# 测试环境统一使用 conftest 里注入的 debug bypass 值作为验证码
VALID_CODE = "888888"


async def test_admin_endpoint_denies_regular_user_with_gov_code(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """普通登录用户访问 admin 端点 → 403 GOV_PERMISSION_DENIED。"""
    response = await client.get("/api/v1/admin/agent-runs", headers=auth_headers)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "GOV_PERMISSION_DENIED"


async def test_admin_endpoint_allows_operator(
    client: AsyncClient, operator_auth_headers: dict[str, str]
) -> None:
    """operator 拥有 admin.runs:read，可读取运营摘要列表。"""
    response = await client.get("/api/v1/admin/agent-runs", headers=operator_auth_headers)
    assert response.status_code == 200, response.text
    assert isinstance(response.json(), list)


async def test_support_role_reads_redacted_run_summaries(
    client: AsyncClient, support_auth_headers: dict[str, str]
) -> None:
    """support 持有 admin.runs:read，可读脱敏摘要；其边界由矩阵单测锁定。"""
    response = await client.get("/api/v1/admin/agent-runs", headers=support_auth_headers)
    assert response.status_code == 200, response.text
    assert isinstance(response.json(), list)


async def test_inactive_user_rejected_with_account_disabled(
    client: AsyncClient, db: AsyncSession, test_user: User
) -> None:
    """is_active=False 的用户即使 token 有效也拿不到任何资源 → 401。"""
    test_user.is_active = False
    await db.commit()

    headers = {"Authorization": f"Bearer {create_access_token(str(test_user.id))}"}
    response = await client.get("/api/v1/auth/me", headers=headers)
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "AUTH_ACCOUNT_DISABLED"


async def test_register_binds_personal_tenant(client: AsyncClient, db: AsyncSession) -> None:
    """注册路径：建号成功后用户必须已绑定 personal 租户。"""
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "rbac-register@example.com",
            "password": "RbacPass1!",
            "username": "rbacregister",
            "verifyCode": VALID_CODE,
        },
    )
    assert response.status_code == 201, response.text

    user = (
        await db.execute(select(User).where(User.email == "rbac-register@example.com"))
    ).scalar_one()
    assert user.tenant_id is not None
    assert user.role == "user"


async def test_oauth_new_user_binds_personal_tenant(
    client: AsyncClient,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OAuth 回调路径：全新建号的用户必须已绑定 personal 租户。"""
    monkeypatch.setattr(settings, "github_client_id", "test-client-id")
    monkeypatch.setattr(settings, "github_client_secret", "test-client-secret")
    monkeypatch.setattr(settings, "web_app_url", "http://localhost:3000")
    monkeypatch.setattr(
        settings, "github_redirect_uri", "http://localhost:8000/api/v1/auth/github/callback"
    )

    store: dict[str, str] = {}

    class _FakeRedis:
        async def setex(self, key: str, ttl: int, value: str) -> bool:  # noqa: ARG001
            store[key] = value
            return True

        async def get(self, key: str) -> str | None:
            return store.get(key)

        async def delete(self, key: str) -> int:
            return 1 if store.pop(key, None) is not None else 0

        async def getdel(self, key: str) -> str | None:
            return store.pop(key, None)

    monkeypatch.setattr(oauth_service, "redis_client", _FakeRedis())

    async def fake_exchange(code: str) -> str:  # noqa: ARG001
        return "gh-access-token"

    async def fake_profile(token: str) -> dict[str, str]:  # noqa: ARG001
        return {
            "provider_id": "rbac-10086",
            "email": "rbac-oauth@example.com",
            "login": "rbacoauth",
            "avatar_url": "",
        }

    monkeypatch.setattr(oauth_service, "_exchange_code_for_token", fake_exchange)
    monkeypatch.setattr(oauth_service, "_fetch_github_profile", fake_profile)

    authorize = await client.get("/api/v1/auth/github", follow_redirects=False)
    assert authorize.status_code == 302
    state = next(iter(store)).removeprefix("oauth:github:state:")

    callback = await client.get(
        "/api/v1/auth/github/callback",
        params={"code": "abc", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 302
    query = parse_qs(urlparse(callback.headers["location"]).query)
    assert "access_token" in query

    user = (await db.execute(select(User).where(User.github_id == "rbac-10086"))).scalar_one()
    assert user.tenant_id is not None


async def test_login_preserves_tenant_for_legacy_user(
    client: AsyncClient, db: AsyncSession
) -> None:
    """存量用户登录成功后保留既有个人租户绑定。"""
    legacy = User(
        email="rbac-legacy@example.com",
        username="rbaclegacy",
        hashed_password=hash_password("LegacyPass1!"),
    )
    db.add(legacy)
    await ensure_personal_tenant(db, legacy)
    await db.commit()
    tenant_id = legacy.tenant_id

    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "rbac-legacy@example.com", "password": "LegacyPass1!"},
    )
    assert response.status_code == 200, response.text

    await db.refresh(legacy)
    assert legacy.tenant_id == tenant_id


async def test_login_grants_platform_admin_from_allowlist(
    client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """登录成功路径按 platform_admin_user_ids 白名单授予 platform_admin 角色。"""
    user = User(
        email="rbac-bootstrap@example.com",
        username="rbacbootstrap",
        hashed_password=hash_password("Bootstrap1!"),
    )
    db.add(user)
    await ensure_personal_tenant(db, user)
    await db.commit()
    monkeypatch.setattr(settings, "platform_admin_user_ids", str(user.id))

    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "rbac-bootstrap@example.com", "password": "Bootstrap1!"},
    )
    assert response.status_code == 200, response.text

    await db.refresh(user)
    assert user.role == "platform_admin"
