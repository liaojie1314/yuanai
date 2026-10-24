"""多租户与用户角色的治理服务：personal 租户懒建与平台管理员授予。"""

from __future__ import annotations

import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.tenant import Tenant, TenantKind
from app.models.user import User

# 角色白名单：7 值；workspace_* 为 Phase 9 工作空间的占位角色，本轮无任何权限点。
ROLES: tuple[str, ...] = (
    "user",
    "support",
    "operator",
    "security_admin",
    "platform_admin",
    "workspace_member",
    "workspace_admin",
)


def validate_role(role: str) -> str:
    """校验角色值是否在白名单内，合法时原样返回，非法值抛 ValueError。"""

    if role not in ROLES:
        raise ValueError(f"非法角色: {role}")
    return role


def _platform_admin_allowlist() -> set[str]:
    """解析 platform_admin_user_ids 白名单（逗号分隔，容忍空格与空段）。"""

    return {item.strip() for item in settings.platform_admin_user_ids.split(",") if item.strip()}


async def ensure_personal_tenant(db: AsyncSession, user: User) -> Tenant:
    """幂等创建用户的 personal 租户并绑定 users.tenant_id。

    已绑定且租户仍在时原样返回；否则按 `personal:{username}` 查找既有租户，
    没有才新建（`namespace` 取 `secrets.token_hex(16)` 保证全局唯一）。
    只 flush 不 commit，事务边界由调用方决定。
    """

    if user.tenant_id is not None:
        bound = await db.get(Tenant, user.tenant_id)
        if bound is not None:
            return bound

    name = f"personal:{user.username}"
    tenant = await db.scalar(
        select(Tenant).where(Tenant.kind == TenantKind.personal, Tenant.name == name)
    )
    if tenant is None:
        tenant = Tenant(name=name, namespace=secrets.token_hex(16), kind=TenantKind.personal)
        db.add(tenant)
        await db.flush()

    user.tenant_id = tenant.id
    await db.flush()
    return tenant


async def ensure_platform_admin(db: AsyncSession, user: User) -> User:
    """用户 id 在环境白名单 platform_admin_user_ids 中时授予 platform_admin 角色。

    白名单未命中时不改动现有角色（绝不降级）；只 flush 不 commit。
    """

    if user.role != "platform_admin" and str(user.id) in _platform_admin_allowlist():
        user.role = validate_role("platform_admin")
        await db.flush()
    return user
