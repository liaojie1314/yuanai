"""tenants 表与 users 治理列的落库行为、存量用户回填。"""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import Connection, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant import Tenant, TenantKind
from app.models.user import User

# alembic/versions 不是包，回填函数按文件路径导入，直接测迁移里的真实逻辑
_MIGRATION_PATH = (
    Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "z1d2e3f4a5b6_add_tenants_and_user_governance_columns.py"
)


def _load_backfill() -> Callable[[Connection], None]:
    """从迁移文件加载存量租户回填函数。"""

    spec = importlib.util.spec_from_file_location("_phase8_tenant_migration", _MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    backfill = module.backfill_personal_tenants
    assert callable(backfill)
    return backfill


def _build_user() -> User:
    """构造一个测试用户，邮箱与用户名随机避免唯一约束冲突。"""

    suffix = uuid.uuid4().hex[:12]
    return User(
        email=f"{suffix}@example.com",
        username=f"u{suffix}",
        hashed_password="x",
    )


async def test_tenant_round_trip(db: AsyncSession) -> None:
    """租户可落库并带回默认类型与创建时间。"""

    tenant = Tenant(name="personal:alice", namespace=uuid.uuid4().hex, kind=TenantKind.personal)
    db.add(tenant)
    await db.commit()

    loaded = await db.get(Tenant, tenant.id)

    assert loaded is not None
    assert loaded.kind is TenantKind.personal
    assert loaded.created_at is not None


async def test_tenant_namespace_unique_constraint(db: AsyncSession) -> None:
    """namespace 全局唯一，重复插入被数据库拒绝。"""

    namespace = uuid.uuid4().hex
    db.add(Tenant(name="t1", namespace=namespace, kind=TenantKind.personal))
    await db.commit()
    db.add(Tenant(name="t2", namespace=namespace, kind=TenantKind.personal))

    with pytest.raises(IntegrityError):
        await db.commit()


async def test_user_governance_columns_defaults(db: AsyncSession) -> None:
    """新用户的治理列带安全默认值。"""

    user = _build_user()
    db.add(user)
    await db.commit()

    loaded = await db.get(User, user.id)

    assert loaded is not None
    assert loaded.role == "user"
    assert loaded.is_active is True
    assert loaded.mfa_enabled is False
    assert loaded.mfa_secret_ref is None
    assert loaded.agent_paused is False


async def test_backfill_binds_personal_tenant_for_legacy_users(db: AsyncSession) -> None:
    """存量用户（tenant_id 为空）经迁移回填后全部绑定 personal 租户。"""

    legacy_users = [_build_user() for _ in range(3)]
    db.add_all(legacy_users)
    await db.commit()

    await db.run_sync(_load_backfill())
    await db.commit()
    # 回填走原生 SQL 绕过了 identity map，先让缓存失效再重查；
    # id/username 必须在 expire 前取出，过期实例上的属性访问会触发同步懒加载
    user_ids = [user.id for user in legacy_users]
    usernames = [user.username for user in legacy_users]
    db.expire_all()

    for user_id, username in zip(user_ids, usernames, strict=True):
        reloaded = await db.get(User, user_id)
        assert reloaded is not None
        assert reloaded.tenant_id is not None
        tenant = await db.get(Tenant, reloaded.tenant_id)
        assert tenant is not None
        assert tenant.kind is TenantKind.personal
        assert tenant.name == f"personal:{username}"
        assert len(tenant.namespace) == 32

    namespaces = (await db.scalars(select(Tenant.namespace))).all()
    assert len(namespaces) == len(set(namespaces))
    unbound = await db.scalar(
        select(func.count()).select_from(User).where(User.tenant_id.is_(None))
    )
    assert unbound == 0
