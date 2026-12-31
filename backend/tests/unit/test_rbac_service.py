"""RBAC 权限矩阵的行为契约：权限点全集、角色映射与判定函数。"""

from __future__ import annotations

import pytest

from app.services.governance.rbac_service import (
    PERMISSIONS,
    ROLE_PERMISSIONS,
    has_permission,
)
from app.services.governance.tenant_service import ROLES

# spec §5.1 全部权限点；resource:action 形式，任何一个都不能少或多
EXPECTED_PERMISSIONS: frozenset[str] = frozenset(
    {
        "admin.users:read",
        "admin.users:write",
        "admin.tenants:read",
        "admin.runs:read",
        "admin.approvals:read",
        "admin.tools:read",
        "admin.tools:write",
        "admin.nodes:read",
        "admin.nodes:write",
        "admin.models:read",
        "admin.models:write",
        "admin.costs:read",
        "admin.automations:read",
        "admin.queues:read",
        "admin.dlq:operate",
        "admin.safety:read",
        "admin.audit:read",
        "admin.flags:read",
        "admin.flags:write",
        "admin.policies:read",
        "admin.policies:write",
        "admin.system:read",
        "admin.break_glass:request",
        "admin.break_glass:approve",
        "diag.run:read",
    }
)


def test_permissions_match_spec_full_set() -> None:
    """PERMISSIONS 与 spec §5.1 的 25 个权限点一一对应，不多不少。"""

    assert PERMISSIONS == EXPECTED_PERMISSIONS


def test_role_permissions_cover_all_whitelisted_roles() -> None:
    """矩阵必须为角色白名单里 7 个角色都给出映射，且值都是合法权限点。"""

    assert set(ROLE_PERMISSIONS) == set(ROLES)
    for role, perms in ROLE_PERMISSIONS.items():
        assert perms <= PERMISSIONS, f"{role} 携带了未定义的权限点"


def test_platform_admin_has_every_permission() -> None:
    """platform_admin 全量：任何权限点都不缺。"""

    assert ROLE_PERMISSIONS["platform_admin"] == PERMISSIONS
    for perm in PERMISSIONS:
        assert has_permission("platform_admin", perm)


def test_security_admin_has_safety_cluster_without_user_write() -> None:
    """security_admin 只治安全簇：审计/策略/break-glass/安全事件，不能写用户。"""

    security_admin = ROLE_PERMISSIONS["security_admin"]
    for perm in (
        "admin.audit:read",
        "admin.policies:read",
        "admin.policies:write",
        "admin.safety:read",
        "admin.break_glass:request",
        "admin.break_glass:approve",
        "admin.runs:read",
        "admin.users:read",
        "admin.system:read",
        "diag.run:read",
    ):
        assert has_permission("security_admin", perm)
    assert "admin.users:write" not in security_admin
    assert not has_permission("security_admin", "admin.users:write")
    assert not has_permission("security_admin", "admin.dlq:operate")


def test_operator_cannot_approve_break_glass() -> None:
    """operator 可发起 break-glass 但绝不能批准，也不能写用户/策略。"""

    operator = ROLE_PERMISSIONS["operator"]
    for perm in (
        "admin.users:read",
        "admin.runs:read",
        "admin.approvals:read",
        "admin.tools:read",
        "admin.tools:write",
        "admin.nodes:read",
        "admin.nodes:write",
        "admin.models:read",
        "admin.models:write",
        "admin.costs:read",
        "admin.automations:read",
        "admin.queues:read",
        "admin.dlq:operate",
        "admin.safety:read",
        "admin.tenants:read",
        "admin.audit:read",
        "admin.flags:read",
        "admin.flags:write",
        "admin.system:read",
        "diag.run:read",
        "admin.break_glass:request",
    ):
        assert has_permission("operator", perm), perm
    assert not has_permission("operator", "admin.break_glass:approve")
    assert not has_permission("operator", "admin.users:write")
    assert not has_permission("operator", "admin.policies:write")
    del operator


def test_support_has_exactly_two_permissions() -> None:
    """support 仅脱敏诊断：diag.run:read 与 admin.runs:read，无其他任何权限。"""

    assert ROLE_PERMISSIONS["support"] == frozenset({"diag.run:read", "admin.runs:read"})
    assert has_permission("support", "diag.run:read")
    assert has_permission("support", "admin.runs:read")
    for perm in PERMISSIONS - {"diag.run:read", "admin.runs:read"}:
        assert not has_permission("support", perm), perm


@pytest.mark.parametrize("role", ["workspace_member", "workspace_admin", "user"])
def test_plain_roles_have_zero_admin_permissions(role: str) -> None:
    """workspace_*/user 无任何 admin 权限点（workspace_* 本轮为占位）。"""

    assert ROLE_PERMISSIONS[role] == frozenset()
    for perm in PERMISSIONS:
        assert not has_permission(role, perm), f"{role} 不应拥有 {perm}"


def test_has_permission_rejects_unknown_role_and_permission() -> None:
    """未知角色与未知权限点一律拒绝，绝不默认放行。"""

    assert not has_permission("super_admin", "admin.runs:read")
    assert not has_permission("operator", "admin.nonexistent:read")
    assert not has_permission("", "admin.runs:read")
