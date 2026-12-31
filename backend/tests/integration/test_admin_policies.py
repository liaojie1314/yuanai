"""策略发布必须版本化、隔离作用域并由真实运行时解析消费。"""

import asyncio

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.policy import PolicyVersion
from app.models.user import User
from app.services.governance import policy_service


async def test_policy_publication_is_versioned_and_consumed(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    admin_auth_headers: dict[str, str],
) -> None:
    """新版本改变未来解析结果，历史版本和旧引用保持不变。"""
    first = await client.post(
        "/api/v1/admin/policies",
        headers=admin_auth_headers,
        json={"scope": "platform", "rules": {"denied_tools": ["calculate"]}},
    )
    assert first.status_code == 201, first.text
    assert first.json()["version"] == 1
    effective = await policy_service.resolve(db, test_user.tenant_id, test_user.id)
    assert effective.rules["denied_tools"] == ["calculate"]
    second = await client.post(
        "/api/v1/admin/policies",
        headers=admin_auth_headers,
        json={"scope": "platform", "rules": {"denied_tools": []}},
    )
    assert second.status_code == 201
    assert second.json()["version"] == 2
    effective = await policy_service.resolve(db, test_user.tenant_id, test_user.id)
    assert effective.rules["denied_tools"] == []
    original = await db.get(PolicyVersion, first.json()["id"])
    assert original is not None and original.rules["denied_tools"] == ["calculate"]
    listed = await client.get("/api/v1/admin/policies?limit=1&offset=1", headers=admin_auth_headers)
    assert listed.json()["total"] == 2
    assert listed.json()["versions"][0]["version"] == 1


async def test_policy_scope_rejects_cross_tenant_user(
    client: AsyncClient,
    test_user: User,
    admin_user: User,
    admin_auth_headers: dict[str, str],
) -> None:
    """用户策略必须带真实一致的租户和用户，不能将他人规则接到别的租户。"""
    mismatched = await client.post(
        "/api/v1/admin/policies",
        headers=admin_auth_headers,
        json={
            "scope": "user",
            "tenantId": str(admin_user.tenant_id),
            "userId": str(test_user.id),
            "rules": {},
        },
    )
    assert mismatched.status_code == 404
    invalid = await client.post(
        "/api/v1/admin/policies",
        headers=admin_auth_headers,
        json={"scope": "platform", "userId": str(test_user.id), "rules": {}},
    )
    assert invalid.status_code == 422


async def test_policy_strict_rules_reject_invalid_budget(
    client: AsyncClient,
    admin_auth_headers: dict[str, str],
) -> None:
    """规则写入复用运行时严格校验，拒绝负数与未知规则。"""
    for rules in ({"budgets": {"max_tokens_per_run": -1}}, {"unknown": True}):
        response = await client.post(
            "/api/v1/admin/policies",
            headers=admin_auth_headers,
            json={"scope": "platform", "rules": rules},
        )
        assert response.status_code == 422, response.text


async def test_concurrent_platform_versions_are_unique(
    db: AsyncSession,
    admin_user: User,
) -> None:
    """NULL 主体作用域也必须用事务锁防止并发分配同一版本号。"""
    from app.schemas.admin_policies import PolicyPublishRequest
    from app.services.governance import admin_policies
    from tests.conftest import TestSessionLocal

    async def publish():
        async with TestSessionLocal() as session:
            actor = await session.get(User, admin_user.id)
            assert actor is not None
            return await admin_policies.publish_version(
                session, actor, PolicyPublishRequest(scope="platform", rules={"denied_tools": []})
            )

    responses = await asyncio.gather(publish(), publish())
    assert sorted(response.version for response in responses) == [1, 2]
    versions = list(
        await db.scalars(select(PolicyVersion).where(PolicyVersion.scope == "platform"))
    )
    assert len(versions) == 2
