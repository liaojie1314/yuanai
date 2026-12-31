"""后台只读运营视图的真实数据、分页和错误边界。"""

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User


async def test_users_search_and_pagination_use_backend(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    admin_auth_headers: dict[str, str],
) -> None:
    """搜索真实用户，越过结果页为空，非法分页不能触发数据库错误。"""
    response = await client.get(
        "/api/v1/admin/users", params={"q": test_user.email, "limit": 1}, headers=admin_auth_headers
    )
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["users"][0]["id"] == str(test_user.id)
    empty = await client.get(
        "/api/v1/admin/users",
        params={"q": test_user.email, "offset": 1},
        headers=admin_auth_headers,
    )
    assert empty.json()["users"] == []
    invalid = await client.get(
        "/api/v1/admin/users", params={"limit": -1}, headers=admin_auth_headers
    )
    assert invalid.status_code == 422


async def test_role_change_persists_and_appears_in_audit(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    admin_auth_headers: dict[str, str],
) -> None:
    """后台角色变更与审计都通过真实服务持久化。"""
    response = await client.patch(
        f"/api/v1/admin/users/{test_user.id}",
        json={"role": "support", "isActive": False},
        headers=admin_auth_headers,
    )
    assert response.status_code == 204
    await db.refresh(test_user)
    assert test_user.role == "support" and test_user.is_active is False
    audit = await client.get(
        "/api/v1/admin/audit-log",
        params={"action": "admin.user.update"},
        headers=admin_auth_headers,
    )
    assert audit.status_code == 200
    assert audit.json()["events"][0]["resourceId"] == str(test_user.id)
    assert audit.json()["chainValid"] is True


async def test_tenants_and_safety_empty_views_are_valid(
    client: AsyncClient,
    admin_auth_headers: dict[str, str],
) -> None:
    """租户返回真实成员计数，空安全事件返回明确空列表。"""
    tenants = await client.get("/api/v1/admin/tenants", headers=admin_auth_headers)
    assert tenants.status_code == 200
    assert tenants.json()["tenants"][0]["members"] == 1
    events = await client.get(
        "/api/v1/admin/safety-events",
        params={"kind": "nonexistent-test-kind"},
        headers=admin_auth_headers,
    )
    assert events.status_code == 200
    assert events.json()["events"] == []


async def test_audit_and_safety_hide_unapproved_content_fields(
    client: AsyncClient,
    db: AsyncSession,
    admin_auth_headers: dict[str, str],
) -> None:
    """历史事件的任意 detail 字段不能绕过后台默认脱敏边界。"""
    from app.services.governance import audit_service, flag_service

    detail = {
        "code": "SYNTHETIC_ERROR",
        "content": "private synthetic content",
        "secret": "synthetic-token",
    }
    await audit_service.record(db, action="test.redaction", detail=detail)
    await flag_service.record_safety_event(db, kind="test.redaction", detail=detail)
    await db.commit()
    for path in (
        "/api/v1/admin/audit-log?action=test.redaction",
        "/api/v1/admin/safety-events?kind=test.redaction",
    ):
        response = await client.get(path, headers=admin_auth_headers)
        assert response.status_code == 200
        assert "private synthetic content" not in response.text
        assert "synthetic-token" not in response.text
        assert response.json()["events"][0]["detail"]["code"] == "SYNTHETIC_ERROR"
