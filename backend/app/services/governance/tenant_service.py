"""多租户与用户角色的治理服务：personal 租户懒建与平台管理员授予。"""

from __future__ import annotations

import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.tenant import Tenant, TenantKind
from app.models.user import User

# 角色白名单：workspace_* 为工作空间的占位角色，尚无权限点。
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

    已绑定时原样返回，租户行缺失抛 LookupError；未绑定时按稳定用户 ID 查找既有租户，
    没有才新建（`namespace` 取 `secrets.token_hex(16)` 保证全局唯一）。
    只 flush 不 commit，事务边界由调用方决定。
    """

    # 查询不能自动插入尚未绑定租户的 pending 用户。
    with db.no_autoflush:
        if user.tenant_id is not None:
            bound = await db.get(Tenant, user.tenant_id)
            if bound is None:
                raise LookupError(f"用户绑定的租户不存在: {user.tenant_id}")
            return bound

        if user.id is None:
            user.id = uuid.uuid4()
        name = f"personal:{user.id}"
        tenant = await db.scalar(
            select(Tenant).where(Tenant.kind == TenantKind.personal, Tenant.name == name)
        )
    if tenant is None:
        tenant = Tenant(
            id=uuid.uuid4(), name=name, namespace=secrets.token_hex(16), kind=TenantKind.personal
        )
        db.add(tenant)
    user.tenant_id = tenant.id
    # 没有 ORM relationship 的外键依赖需要显式先写租户；其他待建用户由各自调用绑定。
    await db.flush([tenant])
    await db.flush([user])
    return tenant


async def ensure_platform_admin(db: AsyncSession, user: User) -> User:
    """用户 id 在环境白名单 platform_admin_user_ids 中时授予 platform_admin 角色。

    白名单未命中时不改动现有角色（绝不降级）；只 flush 不 commit。
    """

    if user.role != "platform_admin" and str(user.id) in _platform_admin_allowlist():
        user.role = validate_role("platform_admin")
        await db.flush()
    return user


async def tenant_namespace(db: AsyncSession, tenant_id: uuid.UUID) -> str:
    """按租户 id 取 namespace；对象存储 key 前缀 `tenant/{namespace}/…` 引用它。"""

    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise LookupError(f"租户不存在: {tenant_id}")
    return tenant.namespace


async def tenant_id_of_user(db: AsyncSession, user_id: uuid.UUID) -> uuid.UUID:
    """按 user_id 解析其所属租户 id，未绑定租户时抛错。

    供拿不到 TenantContext 的 worker 场景使用：内存检索、节点作业等只有
    user_id 的写入路径据此落租户，绝不允许静默写成 NULL。
    """

    tenant_id = await db.scalar(select(User.tenant_id).where(User.id == user_id))
    if tenant_id is None:
        raise LookupError(f"用户尚未绑定租户: {user_id}")
    return tenant_id
