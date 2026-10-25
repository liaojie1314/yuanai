"""flag_service 作用域判定、灰度分桶、semver 匹配与缓存失效的行为契约。"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncGenerator

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.feature_flag import FeatureFlag
from app.models.safety_event import SafetyEvent, SafetySeverity
from app.models.user import User
from app.services.governance import flag_service
from app.services.governance.flag_service import (
    AGENT_PAUSED_KEY,
    NODE_DISABLED_PREFIX,
    TOOL_DISABLED_PREFIX,
    VERSION_KEY,
    enabled,
    is_tool_disabled,
    match_semver,
    record_safety_event,
    upsert_flag,
)
from tests.conftest import TestSessionLocal


class _FakeRedis:
    """进程内假 Redis：只实现 flag_service 用到的 get/incr。"""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def incr(self, key: str) -> int:
        current = int(self.store.get(key) or "0") + 1
        self.store[key] = str(current)
        return current


class _BrokenRedis:
    """模拟 Redis 不可用：所有操作抛连接错误。"""

    async def get(self, key: str) -> str | None:
        raise ConnectionError("redis down")

    async def incr(self, key: str) -> int:
        raise ConnectionError("redis down")


@pytest.fixture(autouse=True)
def _reset_flag_cache() -> AsyncGenerator[None, None]:
    """用例间清空进程内 flag 缓存，避免截断后的脏数据泄漏。"""

    flag_service.reset_cache()
    yield
    flag_service.reset_cache()


@pytest.fixture(autouse=True)
def fake_flag_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    """单元测试用进程内假 Redis，保证版本键行为确定且不依赖外部环境。"""

    fake = _FakeRedis()
    monkeypatch.setattr(flag_service, "redis_client", fake)
    return fake


def _user(tenant_id: uuid.UUID | None = None) -> User:
    """构造一个带显式 id 的未持久化用户，供作用域判定使用。"""

    return User(
        id=uuid.uuid4(),
        email=f"{uuid.uuid4().hex[:12]}@example.com",
        username=f"u{uuid.uuid4().hex[:12]}",
        tenant_id=tenant_id,
    )


async def test_unknown_flag_is_disabled(db: AsyncSession) -> None:
    """不存在的 flag 一律视为关闭。"""

    assert await enabled(db, "never.created") is False


async def test_global_enabled_flag_is_true_for_any_user(db: AsyncSession) -> None:
    """全局开启的 flag 对无作用域限制的任意用户都为真。"""

    await upsert_flag(db, "feat.demo", enabled=True, description="演示")
    await db.commit()

    assert await enabled(db, "feat.demo") is True
    assert await enabled(db, "feat.demo", _user()) is True


async def test_disabled_flag_is_false_even_with_scopes(db: AsyncSession) -> None:
    """enabled=False 时无论作用域如何匹配都返回 False。"""

    user = _user()
    await upsert_flag(db, "feat.off", enabled=False, user_ids=[str(user.id)])
    await db.commit()

    assert await enabled(db, "feat.off", user) is False


async def test_tenant_scope_allows_only_listed_tenants(db: AsyncSession) -> None:
    """tenant_ids 非空时用户租户必须在列，无租户或匿名用户不通过。"""

    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    in_scope = _user(tenant_a)
    out_scope = _user(tenant_b)
    no_tenant = _user(None)
    await upsert_flag(db, "feat.tenant", enabled=True, tenant_ids=[str(tenant_a)])
    await db.commit()

    assert await enabled(db, "feat.tenant", in_scope) is True
    assert await enabled(db, "feat.tenant", out_scope) is False
    assert await enabled(db, "feat.tenant", no_tenant) is False
    assert await enabled(db, "feat.tenant") is False


async def test_user_scope_allows_only_listed_users(db: AsyncSession) -> None:
    """user_ids 非空时用户必须在列，匿名用户不通过。"""

    allowed = _user()
    other = _user()
    await upsert_flag(db, "feat.users", enabled=True, user_ids=[str(allowed.id)])
    await db.commit()

    assert await enabled(db, "feat.users", allowed) is True
    assert await enabled(db, "feat.users", other) is False
    assert await enabled(db, "feat.users") is False


@pytest.mark.parametrize(
    ("spec", "version", "expected"),
    [
        (">=1.2.0 <2.0.0", "1.2.0", True),
        (">=1.2.0 <2.0.0", "1.9.9", True),
        (">=1.2.0 <2.0.0", "2.0.0", False),
        (">=1.2.0 <2.0.0", "1.1.9", False),
        ("^1.4.0", "1.4.5", True),
        ("^1.4.0", "1.99.0", True),
        ("^1.4.0", "2.0.0", False),
        ("^0.2.3", "0.2.9", True),
        ("^0.2.3", "0.3.0", False),
        ("3.1.4", "3.1.4", True),
        ("3.1.4", "3.1.5", False),
        (">=1.0.0", "1.0.0", True),
        ("<=2.0.0", "2.0.0", True),
        ("<=2.0.0", "2.0.1", False),
    ],
)
def test_match_semver_ranges(spec: str, version: str, expected: bool) -> None:
    """semver 区间匹配覆盖 >=、<、^、<= 与精确版本。"""

    assert match_semver(spec, version) is expected


def test_match_semver_requires_all_conditions() -> None:
    """同一 spec 内多条件必须同时满足（AND）。"""

    assert match_semver(">=1.0.0 <1.5.0", "1.4.9") is True
    assert match_semver(">=1.0.0 <1.5.0", "1.5.0") is False


def test_match_semver_rejects_unparseable_versions() -> None:
    """无法解析的版本号不命中任何区间。"""

    assert match_semver(">=1.0.0", "not-a-version") is False
    assert match_semver("", "1.2.3") is False


async def test_client_version_scope_requires_hit(db: AsyncSession) -> None:
    """client_versions 非空时客户端版本必须命中区间，缺失版本不通过。"""

    await upsert_flag(db, "feat.client", enabled=True, client_versions=[">=1.2.0 <2.0.0"])
    await db.commit()

    assert await enabled(db, "feat.client", _user(), "1.4.0") is True
    assert await enabled(db, "feat.client", _user(), "2.1.0") is False
    assert await enabled(db, "feat.client", _user(), None) is False


async def test_any_client_version_spec_matches(db: AsyncSession) -> None:
    """client_versions 列表内任一区间命中即通过（OR），区间内多条件 AND。"""

    await upsert_flag(
        db,
        "feat.multi",
        enabled=True,
        client_versions=[">=3.0.0 <4.0.0", "^1.4.0"],
    )
    await db.commit()

    assert await enabled(db, "feat.multi", _user(), "3.2.0") is True
    assert await enabled(db, "feat.multi", _user(), "1.5.2") is True
    assert await enabled(db, "feat.multi", _user(), "2.0.0") is False


async def test_rollout_percent_bucket_is_stable_per_user(db: AsyncSession) -> None:
    """同一用户在任意次评估中的分桶结果稳定，与 sha1 公式一致。"""

    key = "feat.rollout"
    user = _user()
    await upsert_flag(db, key, enabled=True, rollout_percent=50)
    await db.commit()

    expected_bucket = int(hashlib.sha1(f"{key}:{user.id}".encode()).hexdigest(), 16) % 100
    first = await enabled(db, key, user)
    second = await enabled(db, key, user)

    assert first is second
    assert first is (expected_bucket < 50)


async def test_rollout_percent_boundaries(db: AsyncSession) -> None:
    """0% 全拒、100% 全放、匿名用户不放行。"""

    user = _user()
    await upsert_flag(db, "feat.zero", enabled=True, rollout_percent=0)
    await upsert_flag(db, "feat.full", enabled=True, rollout_percent=100)
    await upsert_flag(db, "feat.anon", enabled=True, rollout_percent=100)
    await db.commit()

    assert await enabled(db, "feat.zero", user) is False
    assert await enabled(db, "feat.full", user) is True
    assert await enabled(db, "feat.anon") is False


async def test_all_scopes_must_pass_together(db: AsyncSession) -> None:
    """作用域同时存在时必须全部通过（AND）。"""

    tenant_id = uuid.uuid4()
    user = User(
        id=uuid.uuid4(),
        email="scoped@example.com",
        username="scoped",
        tenant_id=tenant_id,
    )
    await upsert_flag(
        db,
        "feat.strict",
        enabled=True,
        tenant_ids=[str(tenant_id)],
        user_ids=[str(user.id)],
        client_versions=[">=1.0.0"],
        rollout_percent=100,
    )
    await db.commit()

    assert await enabled(db, "feat.strict", user, "1.2.3") is True
    # 租户不匹配
    assert await enabled(db, "feat.strict", _user(uuid.uuid4()), "1.2.3") is False
    # 客户端版本不匹配
    assert await enabled(db, "feat.strict", user, "0.9.0") is False
    # 缺客户端版本
    assert await enabled(db, "feat.strict", user, None) is False


async def test_flag_update_invalidates_cache_immediately(db: AsyncSession) -> None:
    """写路径更新 flag 后，新评估立即看到新值（不等 30s TTL）。"""

    await upsert_flag(db, "feat.flip", enabled=True)
    await db.commit()
    assert await enabled(db, "feat.flip") is True

    await upsert_flag(db, "feat.flip", enabled=False)
    await db.commit()
    assert await enabled(db, "feat.flip") is False


async def test_redis_version_bump_invalidates_local_cache(
    db: AsyncSession, fake_flag_redis: _FakeRedis
) -> None:
    """其他进程改库后 bump 版本键，本进程的评估立即重查库。"""

    await upsert_flag(db, "feat.cross", enabled=True)
    await db.commit()
    assert await enabled(db, "feat.cross") is True

    # 模拟另一进程：用独立会话直接改库并 bump 版本键（不经过本进程写路径）
    async with TestSessionLocal() as other_session:
        row = await other_session.scalar(
            select(FeatureFlag).where(FeatureFlag.key == "feat.cross")
        )
        assert row is not None
        row.enabled = False
        await other_session.commit()
    await fake_flag_redis.incr(VERSION_KEY)

    assert await enabled(db, "feat.cross") is False


async def test_redis_outage_degrades_to_ttl_cache(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Redis 不可用时降级为纯 TTL 缓存：评估与写路径都不崩、不 fail closed。"""

    monkeypatch.setattr(flag_service, "redis_client", _BrokenRedis())
    await upsert_flag(db, "feat.degraded", enabled=True)
    await db.commit()

    assert await enabled(db, "feat.degraded") is True
    await upsert_flag(db, "feat.degraded", enabled=False)
    await db.commit()
    assert await enabled(db, "feat.degraded") is False


async def test_is_tool_disabled_uses_prefixed_key(db: AsyncSession) -> None:
    """is_tool_disabled 评估 tool.<name>.disabled，全局开启对匿名用户也生效。"""

    await upsert_flag(db, f"{TOOL_DISABLED_PREFIX}web_search.disabled", enabled=True)
    await upsert_flag(db, f"{NODE_DISABLED_PREFIX}node-1.disabled", enabled=False)
    await db.commit()

    assert await is_tool_disabled(db, "web_search", _user()) is True
    assert await is_tool_disabled(db, "web_search", None) is True
    assert await is_tool_disabled(db, "other_tool", _user()) is False


async def test_agent_paused_key_constant_shape(db: AsyncSession) -> None:
    """agent.paused 是全局 key，开启后对任意用户判定为暂停。"""

    await upsert_flag(db, AGENT_PAUSED_KEY, enabled=True)
    await db.commit()

    assert await enabled(db, AGENT_PAUSED_KEY, _user()) is True


async def test_record_safety_event_persists_row(db: AsyncSession) -> None:
    """record_safety_event 落库并补全默认值；只 flush 不 commit。"""

    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    event = await record_safety_event(
        db,
        kind="kill_switch",
        severity=SafetySeverity.warning,
        user_id=user_id,
        tenant_id=tenant_id,
        subject_type="tool",
        subject_id="web_search",
        detail={"run_id": "r-1"},
    )
    await db.commit()

    row = await db.scalar(select(SafetyEvent).where(SafetyEvent.kind == "kill_switch"))
    assert row is not None
    assert row.id == event.id
    assert row.severity is SafetySeverity.warning
    assert row.subject_type == "tool"
    assert row.subject_id == "web_search"
    assert row.user_id == user_id
    assert row.tenant_id == tenant_id
    assert row.detail == {"run_id": "r-1"}


async def test_record_safety_event_defaults(db: AsyncSession) -> None:
    """缺省参数下 severity 为 info、detail 为空对象。"""

    await record_safety_event(db, kind="probe")
    await db.commit()

    row = await db.scalar(select(SafetyEvent).where(SafetyEvent.kind == "probe"))
    assert row is not None
    assert row.severity is SafetySeverity.info
    assert row.detail == {}
    assert row.subject_type is None
