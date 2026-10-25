"""RBAC 权限矩阵：权限点全集、角色映射与判定函数（spec §5.1）。

权限点形如 ``resource:action``（如 ``admin.users:read``）；路由通过
``app.api.deps.require_permission`` 声明所需权限点，判定一律走本模块的
``has_permission``，禁止散落 ``is_admin`` 式布尔判断。
"""

from __future__ import annotations

# 权限点全集（spec §5.1）。新增端点所需的权限点必须先登记在这里，
# require_permission 对全集之外的权限点直接拒绝（fail-fast，防止拼错静默 403）。
PERMISSIONS: frozenset[str] = frozenset(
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

# 角色 → 权限点映射。键与 tenant_service.ROLES 白名单一一对应：
# - platform_admin：全量
# - security_admin：审计/策略/break-glass/安全事件簇 + 运行与用户只读
# - operator：运营读写（模型/开关/队列/工具/节点）+ 用量与审计只读，
#   可发起 break-glass 但不能批准
# - support：仅脱敏诊断
# - workspace_member / workspace_admin：Phase 9 占位，本轮无任何权限点
# - user：无 admin 权限点
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "platform_admin": PERMISSIONS,
    "security_admin": frozenset(
        {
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
        }
    ),
    "operator": frozenset(
        {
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
        }
    ),
    "support": frozenset({"diag.run:read", "admin.runs:read"}),
    "workspace_member": frozenset(),
    "workspace_admin": frozenset(),
    "user": frozenset(),
}


def has_permission(role: str, perm: str) -> bool:
    """判断角色是否拥有指定权限点；未知角色与未知权限点一律拒绝。"""

    return perm in ROLE_PERMISSIONS.get(role, frozenset())
