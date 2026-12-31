"""Agent 创建口双闸契约：env 引导闸保留旧语义，DB flag 与个人暂停列补闸。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.agent import _agent_enabled_for
from app.core.config import settings
from app.models.user import User
from app.services.governance import flag_service
from app.services.governance.flag_service import AGENT_PAUSED_KEY, upsert_flag


@pytest.fixture(autouse=True)
def _reset_flag_cache() -> None:
    """用例间清空进程内 flag 缓存，避免截断后的脏数据泄漏。"""

    flag_service.reset_cache()


@pytest.fixture(autouse=True)
def fake_flag_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    """用进程内假 Redis 替换 flag_service 的客户端，避免跨 event loop 共享连接。"""

    class _FakeRedis:
        async def get(self, key: str) -> str | None:
            del key
            return None

        async def incr(self, key: str) -> int:
            del key
            return 1

    monkeypatch.setattr(flag_service, "redis_client", _FakeRedis())


def _build_user(agent_paused: bool = False) -> User:
    """构造一个带显式 id 的未持久化用户。"""

    suffix = uuid.uuid4().hex[:12]
    return User(
        id=uuid.uuid4(),
        email=f"{suffix}@example.com",
        username=f"u{suffix}",
        agent_paused=agent_paused,
    )


async def test_agent_is_disabled_by_default(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """env 关闭且白名单为空时拒绝（保留旧语义）。"""

    monkeypatch.setattr(settings, "agent_enabled", False)
    monkeypatch.setattr(settings, "agent_allowlist_user_ids", "")
    assert await _agent_enabled_for(db, _build_user()) is False


async def test_agent_allowlist_enables_only_selected_users(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """env 关闭时仅白名单用户放行（保留旧语义）。"""

    selected = _build_user()
    other = _build_user()
    monkeypatch.setattr(settings, "agent_enabled", False)
    monkeypatch.setattr(settings, "agent_allowlist_user_ids", f" {selected.id} ")
    assert await _agent_enabled_for(db, selected) is True
    assert await _agent_enabled_for(db, other) is False


async def test_agent_paused_flag_blocks_even_when_env_enabled(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DB 闸 agent.paused 开启时，即使 env 全开也拒绝创建。"""

    monkeypatch.setattr(settings, "agent_enabled", True)
    await upsert_flag(db, AGENT_PAUSED_KEY, enabled=True)
    await db.commit()

    assert await _agent_enabled_for(db, _build_user()) is False


async def test_agent_paused_flag_absent_keeps_env_semantics(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无 agent.paused flag 行为保持 env 语义不变。"""

    monkeypatch.setattr(settings, "agent_enabled", True)
    assert await _agent_enabled_for(db, _build_user()) is True


async def test_user_agent_paused_column_blocks_run_creation(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """users.agent_paused 为 True 的持久化用户被个人暂停闸拒绝。"""

    monkeypatch.setattr(settings, "agent_enabled", True)
    test_user.agent_paused = True
    await db.commit()
    assert await _agent_enabled_for(db, test_user) is False
    test_user.agent_paused = False
    await db.commit()
    assert await _agent_enabled_for(db, test_user) is True
