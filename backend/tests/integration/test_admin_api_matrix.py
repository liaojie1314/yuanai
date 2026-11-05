"""admin API 权限矩阵：从路由注册表自动枚举，任何未声明权限的端点直接失败。"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.user import User
from app.services.governance.rbac_service import has_permission

# 路径前缀 → 该面全部端点统一的权限点（新端点继承所属面的权限；
# 特例逐条列出）。矩阵测试的意义是「没有裸奔端点 + 角色边界正确」。
EXPECTED_ADMIN_PERMS: dict[str, str] = {
    "/api/v1/admin/agent-runs": "admin.runs:read",
    "/api/v1/admin/approvals": "admin.approvals:read",
    "/api/v1/admin/audit-log": "admin.audit:read",
    "/api/v1/admin/automations": "admin.automations:read",
    "/api/v1/admin/break-glass": "admin.break_glass:request",
    "/api/v1/admin/feature-flags": "admin.flags:read",
    "/api/v1/admin/models": "admin.models:read",
    "/api/v1/admin/nodes": "admin.nodes:read",
    "/api/v1/admin/overview": "admin.runs:read",
    "/api/v1/admin/queues": "admin.queues:read",
    "/api/v1/admin/safety-events": "admin.safety:read",
    "/api/v1/admin/system-health": "admin.system:read",
    "/api/v1/admin/tenants": "admin.tenants:read",
    "/api/v1/admin/usage/cost": "admin.costs:read",
    "/api/v1/admin/users": "admin.users:read",
}

ROLES = ("user", "support", "operator", "security_admin", "platform_admin")


def test_every_admin_path_declares_expected_perm() -> None:
    """枚举出的每个 admin 路径都必须落在 EXPECTED_ADMIN_PERMS 已知面前。"""

    spec = app.openapi()
    paths = {p for p in spec["paths"] if p.startswith("/api/v1/admin")}
    assert paths, "admin 路由未挂载"
    unknown = {p for p in paths if not any(p.startswith(prefix) for prefix in EXPECTED_ADMIN_PERMS)}
    assert not unknown, f"未声明权限预期的 admin 端点: {sorted(unknown)}"


@pytest.mark.parametrize("role", ROLES)
async def test_admin_matrix_overview_and_users(
    client: AsyncClient, db: AsyncSession, role: str
) -> None:
    """按角色断言 overview/users 两类代表端点的可达性（读权限矩阵抽样）。"""

    from app.core.security import create_access_token, mfa_binding
    from app.services.governance.tenant_service import ensure_personal_tenant

    user = User(
        email=f"matrix-{role}@example.com",
        username=f"matrix{role}",
        hashed_password="x",
        role=role,
        mfa_enabled=role in {"operator", "security_admin", "platform_admin"},
        mfa_secret_ref="fixture-mfa-binding"
        if role in {"operator", "security_admin", "platform_admin"}
        else None,
    )
    db.add(user)
    await ensure_personal_tenant(db, user)
    await db.commit()
    proof = mfa_binding(user.mfa_secret_ref) if user.mfa_enabled and user.mfa_secret_ref else None
    headers = {"Authorization": f"Bearer {create_access_token(str(user.id), mfa=proof)}"}

    overview = await client.get("/api/v1/admin/overview", headers=headers)
    users = await client.get("/api/v1/admin/users", headers=headers)
    expected_overview = has_permission(role, "admin.runs:read")
    expected_users = has_permission(role, "admin.users:read")
    assert (overview.status_code == 200) is expected_overview, f"{role}: {overview.status_code}"
    assert (users.status_code == 200) is expected_users, f"{role}: {users.status_code}"
    if not expected_overview:
        assert overview.json()["detail"]["code"] == "GOV_PERMISSION_DENIED"


async def test_admin_responses_never_contain_raw_content(
    client: AsyncClient, admin_user: User, admin_auth_headers: dict[str, str]
) -> None:
    """overview/usage/safety 响应序列化后不得出现正文类键。"""

    for path in (
        "/api/v1/admin/overview",
        "/api/v1/admin/usage/cost",
        "/api/v1/admin/safety-events",
    ):
        resp = await client.get(path, headers=admin_auth_headers)
        assert resp.status_code == 200, f"{path}: {resp.status_code} {resp.text}"
        body = resp.text
        assert '"content"' not in body, path
        assert '"secret"' not in body, path
        assert '"arguments_preview"' not in body, path
