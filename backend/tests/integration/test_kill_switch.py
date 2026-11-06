"""kill switch 集成：工具熔断失败 Step、agent 全局/个人暂停拒绝新 Run。"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncGenerator

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Assistant, SafetyEvent, ToolExecution, User
from app.models.agent_run import AgentRun, AgentRunStatus
from app.services.agent.coordinator import AgentCoordinator
from app.services.agent.errors import AgentErrorCode
from app.services.ai_service import (
    ContentDelta,
    ModelCompleted,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallStart,
)
from app.services.governance import flag_service
from app.services.governance.flag_service import AGENT_PAUSED_KEY, upsert_flag
from app.tools.contracts import ToolRisk, ToolSpec
from app.tools.registry import ToolRegistry
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401


@pytest.fixture(autouse=True)
def _reset_flag_cache() -> None:
    """用例间清空进程内 flag 缓存，避免截断后的脏数据泄漏。"""

    flag_service.reset_cache()


@pytest.fixture(autouse=True)
def fake_flag_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    """用进程内假 Redis 替换 flag_service 的客户端，避免跨 event loop 共享连接。"""

    class _FakeRedis:
        def __init__(self) -> None:
            self.store: dict[str, str] = {}

        async def get(self, key: str) -> str | None:
            return self.store.get(key)

        async def incr(self, key: str) -> int:
            current = int(self.store.get(key) or "0") + 1
            self.store[key] = str(current)
            return current

    monkeypatch.setattr(flag_service, "redis_client", _FakeRedis())


class _ModelScript:
    """按模型轮次返回 provider-neutral 事件的最小脚本。"""

    def __init__(self, rounds: list[list[object]]) -> None:
        self.rounds = rounds
        self.calls = 0

    async def __call__(
        self,
        _model: str,
        _messages: list[dict[str, object]],
        _tools: list[dict[str, object]],
        *,
        enable_thinking: bool = False,
    ) -> AsyncGenerator[object, None]:
        del enable_thinking
        self.calls += 1
        for event in self.rounds.pop(0):
            yield event


def _web_search_registry() -> ToolRegistry:
    """注册一个名为 web_search 的无副作用假工具。"""

    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="web_search",
            description="搜索网页",
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
            risk_level=ToolRisk.read,
            data_region="local",
            execution_location="cloud",
            timeout_seconds=30,
        ),
        lambda _args, _context: {"results": []},
    )
    return registry


def _tool_round() -> list[object]:
    """一轮调用 web_search 的模型事件。"""

    return [
        ToolCallStart(tool_call_id="call-1", name="web_search"),
        ToolCallArgumentsDelta(tool_call_id="call-1", args_chunk=json.dumps({"query": "x"})),
        ToolCallEnd(tool_call_id="call-1"),
        ModelCompleted(finish_reason="tool_calls"),
    ]


async def _persisted_run(db: AsyncSession, user: User) -> AgentRun:
    """创建绑定了助理的持久化 Run（queued 状态）。"""

    assistant = Assistant(
        user_id=user.id,
        tenant_id=user.tenant_id,
        name="kill-switch 助理",
        default_model="runtime-test-model",
        is_default=True,
    )
    db.add(assistant)
    await db.flush()
    run = AgentRun(
        id=uuid.uuid4(),
        user_id=user.id,
        tenant_id=user.tenant_id,
        assistant_id=assistant.id,
        goal="验证 kill switch",
        model="runtime-test-model",
        status=AgentRunStatus.queued,
    )
    db.add(run)
    await db.flush()
    # 持久化后显式加载 steps 集合，避免 coordinator 内的属性访问触发懒加载
    await db.refresh(run, ["steps"])
    return run


async def test_tool_kill_switch_fails_step_with_tool_killed(
    db: AsyncSession, test_user: User
) -> None:
    """工具被熔断后，coordinator 的工具 Step 直接失败且落 safety_event。"""

    await upsert_flag(db, "tool.web_search.disabled", enabled=True)
    await db.commit()
    run = await _persisted_run(db, test_user)
    model = _ModelScript(
        [
            _tool_round(),
            [ContentDelta(token="不应到达"), ModelCompleted()],
        ]
    )
    coordinator = AgentCoordinator(model_stream=model, tool_registry=_web_search_registry())

    result = await coordinator.run(run, db=db)
    await db.commit()

    assert result.status is AgentRunStatus.failed
    assert result.error_code is AgentErrorCode.TOOL_KILLED
    assert run.status is AgentRunStatus.failed
    assert run.error_code == AgentErrorCode.TOOL_KILLED.value
    # 熔断发生在模型轮之后，不再发起下一轮模型调用
    assert model.calls == 1
    # 不产生工具执行记录
    executions = (
        await db.scalars(select(ToolExecution).where(ToolExecution.run_id == run.id))
    ).all()
    assert executions == []
    # 落 kill_switch 安全事件
    event = await db.scalar(
        select(SafetyEvent)
        .where(SafetyEvent.kind == "kill_switch")
        .where(SafetyEvent.subject_id == "web_search")
    )
    assert event is not None
    assert event.subject_type == "tool"
    assert event.user_id == test_user.id
    assert event.tenant_id == test_user.tenant_id


async def test_tool_kill_switch_releases_on_flag_removal(db: AsyncSession, test_user: User) -> None:
    """熔断解除（无 flag 行）后同一工具恢复可执行。"""

    run = await _persisted_run(db, test_user)
    model = _ModelScript(
        [
            _tool_round(),
            [ContentDelta(token="完成"), ModelCompleted()],
        ]
    )
    coordinator = AgentCoordinator(model_stream=model, tool_registry=_web_search_registry())

    result = await coordinator.run(run, db=db)
    await db.commit()

    assert result.status is AgentRunStatus.succeeded


async def test_agent_paused_flag_rejects_new_run_creation(
    db: AsyncSession, test_user: User, client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """agent.paused 全局开启时，新 Run 创建接口拒绝请求。"""

    await upsert_flag(db, AGENT_PAUSED_KEY, enabled=True)
    await db.commit()
    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="暂停助理",
        default_model="runtime-test-model",
        is_default=True,
    )
    db.add(assistant)
    await db.commit()

    response = await client.post(
        "/api/v1/agent/runs",
        headers=auth_headers,
        json={"assistantId": str(assistant.id), "goal": "不应被创建"},
    )

    assert response.status_code == 404, response.text
    runs = (await db.scalars(select(AgentRun).where(AgentRun.user_id == test_user.id))).all()
    assert runs == []


async def test_user_agent_paused_column_rejects_new_run_creation(
    db: AsyncSession, test_user: User, client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """users.agent_paused 列为 True 的用户创建新 Run 被拒。"""

    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="个人暂停助理",
        default_model="runtime-test-model",
        is_default=True,
    )
    db.add(assistant)
    test_user.agent_paused = True
    await db.commit()

    response = await client.post(
        "/api/v1/agent/runs",
        headers=auth_headers,
        json={"assistantId": str(assistant.id), "goal": "不应被创建"},
    )

    assert response.status_code == 404, response.text
    runs = (await db.scalars(select(AgentRun).where(AgentRun.user_id == test_user.id))).all()
    assert runs == []
