"""事件存储、队列、租约和 worker 契约测试。"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

import app.workers.agent_worker as agent_worker_module
from app.models.agent_run import AgentRunStatus
from app.services.agent.event_service import EventStore
from app.services.agent.queue import AgentQueue, QueueItem
from app.workers.agent_worker import AgentWorker, CancellationToken, execute_agent_run
from app.workers.recovery_worker import RecoveryWorker
from tests.unit.test_agent_metrics import metric_value


async def _no_waiting_budget():
    """单元测试占位：无 waiting_budget Run。"""
    return
    yield  # pragma: no cover


async def _always_false() -> bool:
    """单元测试占位：waiting_budget 永不释放。"""
    return False


class FakeRedis:
    """提供测试所需的最小异步 Redis 语义。"""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.expiry: dict[str, int] = {}
        self.lists: dict[str, list[str]] = {}
        self.sets: dict[str, set[str]] = {}
        self.published: list[tuple[str, str]] = []

    async def set(
        self,
        key: str,
        value: str,
        *,
        ex: int | None = None,
        nx: bool = False,
    ) -> bool:
        if nx and key in self.values:
            return False
        self.values[key] = value
        if ex is not None:
            self.expiry[key] = ex
        return True

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def incr(self, key: str) -> int:
        self.values[key] = str(int(self.values.get(key, "0")) + 1)
        return int(self.values[key])

    async def delete(self, key: str) -> int:
        existed = key in self.values
        self.values.pop(key, None)
        self.expiry.pop(key, None)
        return int(existed)

    async def expire(self, key: str, seconds: int) -> bool:
        if key not in self.values:
            return False
        self.expiry[key] = seconds
        return True

    async def rpush(self, key: str, value: str) -> int:
        self.lists.setdefault(key, []).append(value)
        return len(self.lists[key])

    async def lpop(self, key: str) -> str | None:
        values = self.lists.get(key, [])
        return values.pop(0) if values else None

    async def rpoplpush(self, source: str, destination: str) -> str | None:
        values = self.lists.get(source, [])
        if not values:
            return None
        payload = values.pop()
        self.lists.setdefault(destination, []).insert(0, payload)
        return payload

    async def lrem(self, key: str, count: int, value: str) -> int:
        values = self.lists.get(key, [])
        removed = 0
        while value in values and (count == 0 or removed < count):
            values.remove(value)
            removed += 1
        return removed

    async def lrange(self, key: str, start: int, end: int) -> list[str]:
        values = self.lists.get(key, [])
        stop = None if end == -1 else end + 1
        return list(values[start:stop])

    async def sadd(self, key: str, value: str) -> int:
        values = self.sets.setdefault(key, set())
        before = len(values)
        values.add(value)
        return int(len(values) > before)

    async def scard(self, key: str) -> int:
        return len(self.sets.get(key, set()))

    async def srem(self, key: str, value: str) -> int:
        values = self.sets.setdefault(key, set())
        existed = value in values
        values.discard(value)
        return int(existed)

    async def publish(self, channel: str, message: str) -> int:
        self.published.append((channel, message))
        return 1


@dataclass
class FakeEvent:
    """用于测试 EventStore 事务顺序的持久化事件。"""

    run_id: uuid.UUID
    sequence: int
    event_type: str
    payload: dict[str, object]


@pytest.mark.asyncio
async def test_event_store_persists_before_broadcast() -> None:
    """数据库提交完成后才允许广播事件。"""

    order: list[str] = []
    run_id = uuid.uuid4()

    async def persist(event: FakeEvent) -> FakeEvent:
        order.append("persist")
        return event

    async def broadcast(_event: FakeEvent) -> None:
        order.append("broadcast")

    store = EventStore(persist=persist, broadcast=broadcast)
    event = await store.append(run_id, "run_started", {"safe": True})

    assert event.sequence == 1
    assert order == ["persist", "broadcast"]


@pytest.mark.asyncio
async def test_event_store_assigns_monotonic_sequences_per_run() -> None:
    """同一 Run 的连续事件序号严格递增。"""

    store = EventStore(persist=lambda event: _persist_event(event))
    run_id = uuid.uuid4()

    first = await store.append(run_id, "first", {})
    second = await store.append(run_id, "second", {})

    assert (first.sequence, second.sequence) == (1, 2)


@pytest.mark.asyncio
async def test_event_store_replays_after_broadcast_failure() -> None:
    """广播失败不能丢失已提交事件，后续仍可从存储重放。"""

    run_id = uuid.uuid4()
    persisted: list[FakeEvent] = []

    async def persist(event: FakeEvent) -> FakeEvent:
        persisted.append(event)
        return event

    async def broadcast(_event: FakeEvent) -> None:
        raise OSError("redis unavailable")

    store = EventStore(persist=persist, broadcast=broadcast)
    await store.append(run_id, "run_started", {})

    replay = await store.replay(run_id, after_sequence=0)
    assert [event.sequence for event in replay] == [1]
    assert len(persisted) == 1


@pytest.mark.asyncio
async def test_event_store_replays_events_after_long_disconnect_window() -> None:
    """事件持久化后，长时间断线仍按游标完整恢复。"""
    run_id = uuid.uuid4()
    store = EventStore(persist=_persist_event)
    for sequence in range(1, 8):
        await store.append(run_id, "step_completed", {"sequence": sequence})

    replay = await store.replay_after(run_id, after_sequence=2)
    assert [event.sequence for event in replay] == list(range(3, 8))


@pytest.mark.asyncio
async def test_queue_enqueue_and_dequeue_are_idempotent() -> None:
    """重复投递只产生一个待消费项，重复消费不会重复交付。"""

    redis = FakeRedis()
    queue = AgentQueue(redis)
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()

    assert await queue.enqueue(tenant_id, run_id) is True
    assert await queue.enqueue(tenant_id, run_id) is False
    item = await queue.dequeue(tenant_id)
    assert item == QueueItem(tenant_id=tenant_id, run_id=run_id)
    assert await queue.dequeue(tenant_id) is None


@pytest.mark.asyncio
async def test_worker_delivery_is_recovered_before_lease_ack() -> None:
    """worker 在获取租约前崩溃时，processing delivery 不会丢失。"""

    redis = FakeRedis()
    queue = AgentQueue(redis)
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()
    await queue.enqueue(tenant_id, run_id)

    item = await queue.dequeue()
    assert item == QueueItem(tenant_id, run_id)
    assert await queue.recover_inflight() == [item]
    assert await queue.dequeue() == item


@pytest.mark.asyncio
async def test_worker_ack_removes_processing_delivery() -> None:
    """取得租约后 ack，后续恢复扫描不会重复投递。"""

    redis = FakeRedis()
    queue = AgentQueue(redis)
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()
    await queue.enqueue(tenant_id, run_id)
    item = await queue.dequeue()
    assert item is not None
    assert await queue.acquire_lease(tenant_id, run_id, "worker-a") is True
    await queue.acknowledge(item)
    assert await queue.recover_inflight() == []


@pytest.mark.asyncio
async def test_queue_dequeue_respects_tenant_filter() -> None:
    """按租户消费时不会交付另一租户的 Run。"""

    redis = FakeRedis()
    queue = AgentQueue(redis)
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    run_a = uuid.uuid4()
    run_b = uuid.uuid4()
    await queue.enqueue(tenant_b, run_b)
    await queue.enqueue(tenant_a, run_a)

    assert await queue.dequeue(tenant_a) == QueueItem(tenant_a, run_a)
    assert await queue.dequeue(tenant_b) == QueueItem(tenant_b, run_b)


@pytest.mark.asyncio
async def test_lease_renewal_and_cancellation_token() -> None:
    """租约固定 60 秒，支持续租和取消标记。"""

    redis = FakeRedis()
    queue = AgentQueue(redis)
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()

    lease = await queue.acquire_lease(tenant_id, run_id, "worker-a")
    assert lease is True
    assert redis.expiry[queue.lease_key(tenant_id, run_id)] == 60
    assert await queue.renew_lease(tenant_id, run_id, "worker-a") is True
    await queue.cancel(tenant_id, run_id)
    assert await queue.is_cancelled(tenant_id, run_id) is True


class EvalFakeRedis(FakeRedis):
    """模拟真实 Redis eval 的租约脚本返回值。"""

    async def eval(self, _script: str, _numkeys: int, key: str, owner: str, *args: str) -> int:
        if self.values.get(key) != owner:
            return 0
        if args:
            await self.expire(key, int(args[0]))
            return 1
        return await self.delete(key)


@pytest.mark.asyncio
async def test_lease_renewal_and_release_use_eval_when_available() -> None:
    """Redis 原子租约路径只允许原 owner 续租和释放。"""

    redis = EvalFakeRedis()
    queue = AgentQueue(redis)
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()
    assert await queue.acquire_lease(tenant_id, run_id, "worker-a") is True
    assert await queue.renew_lease(tenant_id, run_id, "worker-a") is True
    assert await queue.release_lease(tenant_id, run_id, "worker-b") is False
    assert await queue.release_lease(tenant_id, run_id, "worker-a") is True


@pytest.mark.asyncio
async def test_worker_stops_on_cancellation_and_releases_lease() -> None:
    """取消 token 触发后不再调用执行器，并释放租约。"""

    redis = FakeRedis()
    queue = AgentQueue(redis)
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()
    await queue.enqueue(tenant_id, run_id)
    await queue.cancel(tenant_id, run_id)
    calls: list[QueueItem] = []

    async def handler(item: QueueItem, token: CancellationToken) -> None:
        del token
        calls.append(item)

    worker = AgentWorker(queue, handler, poll_interval=0.001)
    stop_event = asyncio.Event()
    stop_event.set()
    await worker.run(stop_event)

    assert calls == []
    assert await queue.lease_owner(tenant_id, run_id) is None


@pytest.mark.asyncio
async def test_default_worker_handler_executes_agent_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """未注入 handler 时，生产 worker 必须调用 Agent Run 执行器。"""

    redis = FakeRedis()
    queue = AgentQueue(redis)
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()
    await queue.enqueue(tenant_id, run_id)
    calls: list[QueueItem] = []

    async def execute(item: QueueItem, _token: CancellationToken) -> None:
        calls.append(item)

    monkeypatch.setattr(agent_worker_module, "execute_agent_run", execute)
    worker = AgentWorker(queue)

    assert await worker.run_once(asyncio.Event()) is True
    assert calls == [QueueItem(tenant_id, run_id)]


@pytest.mark.asyncio
async def test_worker_execution_uses_controlled_tool_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Worker 创建协调器时应加载全部受控工具，而不是仅加载基础工具。"""

    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()
    run = SimpleNamespace(
        id=run_id,
        user_id=tenant_id,
        assistant_id=uuid.uuid4(),
        status=AgentRunStatus.succeeded,
    )
    assistant = SimpleNamespace(id=run.assistant_id, instructions="使用受控工具")
    expected_registry = object()
    captured: dict[str, object] = {}

    class FakeSession:
        """为 Worker 路径提供最小数据库会话。"""

        def __init__(self) -> None:
            # 依次对应 Run、助理、已批准审批、助理人格四次查询。
            self._results = iter((run, assistant, None, None))

        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def scalar(self, _statement: object) -> object | None:
            return next(self._results)

        async def get(self, _model: object, pk: object) -> object:
            return SimpleNamespace(id=pk, tenant_id=uuid.uuid4())

        async def commit(self) -> None:
            captured["committed"] = True

    class FakeCoordinator:
        """记录 Worker 注入协调器的注册表。"""

        def __init__(
            self, *, tool_registry: object, event_store: object, budget: object = None
        ) -> None:
            captured["registry"] = tool_registry
            captured["event_store"] = event_store
            captured["budget"] = budget

        async def run(self, *_args: object, **kwargs: object) -> None:
            captured["approval_id"] = kwargs["approval_id"]
            captured["persona_fragment"] = kwargs["persona_fragment"]

    monkeypatch.setattr(agent_worker_module, "AsyncSessionLocal", lambda: FakeSession())
    monkeypatch.setattr(agent_worker_module, "AgentCoordinator", FakeCoordinator)
    monkeypatch.setattr(
        agent_worker_module,
        "build_phase6_registry",
        lambda: expected_registry,
        raising=False,
    )

    async def fake_enqueue(*, user_id: uuid.UUID, run_id: uuid.UUID) -> None:
        """记录抽取投递，并确认它发生在 Run 事务提交之后。"""
        captured["enqueued"] = (user_id, run_id)
        captured["enqueued_after_commit"] = captured.get("committed") is True

    monkeypatch.setattr(agent_worker_module, "enqueue_extraction", fake_enqueue)

    await execute_agent_run(
        QueueItem(tenant_id=tenant_id, run_id=run_id),
        SimpleNamespace(is_cancelled=lambda: False),
    )

    from app.core.config import settings
    from app.services.agent.coordinator import CoordinatorBudget

    budget = captured["budget"]
    assert isinstance(budget, CoordinatorBudget)
    assert budget.max_tokens == settings.agent_default_max_tokens
    assert budget.max_cost_cny is not None and budget.max_cost_cny > 0
    assert captured["registry"] is expected_registry
    assert captured["approval_id"] is None
    # 助理没有人格行时必须传空串，调用方据此不插入空 system 消息。
    assert captured["persona_fragment"] == ""
    assert captured["committed"] is True
    assert captured["enqueued"] == (tenant_id, run_id)
    assert captured["enqueued_after_commit"] is True


@pytest.mark.asyncio
async def test_worker_shutdown_cancels_cooperative_handler() -> None:
    """关闭信号会通过 token 让长任务停止，并最终释放租约。"""

    redis = FakeRedis()
    queue = AgentQueue(redis)
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()
    await queue.enqueue(tenant_id, run_id)
    handler_started = asyncio.Event()
    handler_stopped = asyncio.Event()

    async def handler(_item: QueueItem, token: CancellationToken) -> None:
        handler_started.set()
        while True:
            await token.raise_if_cancelled()
            await asyncio.sleep(0)

    worker = AgentWorker(queue, handler, worker_id="worker-b", renewal_interval=0.001)
    stop_event = asyncio.Event()
    task = asyncio.create_task(worker.run_once(stop_event))
    await handler_started.wait()
    stop_event.set()
    await task
    handler_stopped.set()

    assert handler_stopped.is_set()
    assert await queue.lease_owner(tenant_id, run_id) is None


@pytest.mark.asyncio
async def test_worker_stops_cooperative_handler_after_lease_loss() -> None:
    """租约丢失后，续租任务会让执行器停止后续副作用。"""

    redis = FakeRedis()
    queue = AgentQueue(redis)
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()
    await queue.enqueue(tenant_id, run_id)
    handler_started = asyncio.Event()
    handler_stopped = asyncio.Event()

    async def handler(_item: QueueItem, token: CancellationToken) -> None:
        handler_started.set()
        while True:
            await token.raise_if_cancelled()
            await asyncio.sleep(0)

    worker = AgentWorker(queue, handler, worker_id="worker-c", renewal_interval=0.001)
    task = asyncio.create_task(worker.run_once(asyncio.Event()))
    await handler_started.wait()
    await redis.delete(queue.lease_key(tenant_id, run_id))
    await task
    handler_stopped.set()

    assert handler_stopped.is_set()


@pytest.mark.asyncio
async def test_recovery_requeues_running_run_without_lease() -> None:
    """恢复 worker 只重新入队租约丢失的 running Run。"""

    redis = FakeRedis()
    queue = AgentQueue(redis)
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()
    statuses: dict[uuid.UUID, AgentRunStatus] = {run_id: AgentRunStatus.running}

    async def list_running() -> AsyncIterator[tuple[uuid.UUID, uuid.UUID, AgentRunStatus]]:
        yield tenant_id, run_id, statuses[run_id]

    async def requeue(_tenant_id: uuid.UUID, _run_id: uuid.UUID) -> None:
        statuses[_run_id] = AgentRunStatus.queued
        await queue.enqueue(_tenant_id, _run_id)

    recovery = RecoveryWorker(
        queue,
        list_running=list_running,
        requeue=requeue,
        list_waiting_budget=lambda: _no_waiting_budget(),
        release_waiting_budget=lambda t, r: _always_false(),
    )
    before = metric_value('agent_recovery_total{reason="lease_lost"}')
    assert await recovery.recover_once() == 1
    assert statuses[run_id] is AgentRunStatus.queued
    assert await queue.dequeue(tenant_id) == QueueItem(tenant_id, run_id)
    assert metric_value('agent_recovery_total{reason="lease_lost"}') == before + 1


@pytest.mark.asyncio
async def test_recovery_requeues_queued_run_without_pending_marker() -> None:
    """queued 状态但入队失败的 Run 会被恢复 worker 补投。"""

    redis = FakeRedis()
    queue = AgentQueue(redis)
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()

    async def list_recoverable() -> AsyncIterator[tuple[uuid.UUID, uuid.UUID, AgentRunStatus]]:
        yield tenant_id, run_id, AgentRunStatus.queued

    async def requeue(_tenant_id: uuid.UUID, _run_id: uuid.UUID) -> None:
        await queue.enqueue(_tenant_id, _run_id)

    recovery = RecoveryWorker(
        queue,
        list_running=list_recoverable,
        requeue=requeue,
        list_waiting_budget=lambda: _no_waiting_budget(),
        release_waiting_budget=lambda t, r: _always_false(),
    )
    assert await recovery.recover_once() == 1
    assert await queue.dequeue(tenant_id) == QueueItem(tenant_id, run_id)


async def _persist_event(event: FakeEvent) -> FakeEvent:
    """测试用持久化回调。"""

    return event


async def test_queue_timestamp_survives_delivery_recovery_and_ack() -> None:
    """首次入队时间随原始 delivery 保存，恢复和 ACK 不生成新时间。"""
    import json

    redis = FakeRedis()
    queue = AgentQueue(redis)
    user_namespace, run_id = uuid.uuid4(), uuid.uuid4()
    await queue.enqueue(user_namespace, run_id)
    original = redis.lists[queue.queue_key()][0]
    assert json.loads(original)["enqueued_at"]
    item = await queue.dequeue()
    assert item is not None
    assert item.tenant_id == user_namespace
    assert queue._encode_item(item) == original
    await queue.recover_inflight()
    assert redis.lists[queue.queue_key()] == [original]
    await queue.dequeue()
    await queue.acknowledge(item)
    assert redis.lists[queue.processing_key()] == []
    assert not await queue.is_pending(user_namespace, run_id)


async def test_legacy_queue_payload_remains_acknowledgeable() -> None:
    """没有时间字段的旧任务保持原字节编码，兼容历史用户命名空间。"""
    redis = FakeRedis()
    queue = AgentQueue(redis)
    payload = queue._encode_item(QueueItem(uuid.uuid4(), uuid.uuid4()))
    await redis.rpush(queue.queue_key(), payload)
    item = await queue.dequeue()
    assert item is not None and item.enqueued_at is None
    await queue.acknowledge(item)
    assert redis.lists[queue.processing_key()] == []


async def test_consumption_counts_only_handler_dispatch() -> None:
    """空轮询和重复租约不计消费，实际交给执行器的任务计一次且有 TTL。"""
    redis = FakeRedis()
    queue = AgentQueue(redis)

    async def handler(_item: QueueItem, _token: CancellationToken) -> None:
        return None

    worker = AgentWorker(queue, handler)
    assert not await worker.run_once(asyncio.Event())
    assert not any(key.startswith("agent:consumed:") for key in redis.values)
    await queue.enqueue(uuid.uuid4(), uuid.uuid4())
    assert await worker.run_once(asyncio.Event())
    keys = [key for key in redis.values if key.startswith("agent:consumed:")]
    assert len(keys) == 1
    assert redis.values[keys[0]] == "1"
    assert redis.expiry[keys[0]] == 180


async def test_consumption_telemetry_failure_does_not_skip_handler() -> None:
    """消费统计失败不能让已经取得有效租约的任务被跳过。"""

    class FailingCounterRedis(FakeRedis):
        async def incr(self, key: str) -> int:
            raise OSError("synthetic metrics outage")

    redis = FailingCounterRedis()
    queue = AgentQueue(redis)
    calls = []

    async def handler(item: QueueItem, _token: CancellationToken) -> None:
        calls.append(item.run_id)

    user_id, run_id = uuid.uuid4(), uuid.uuid4()
    await queue.enqueue(user_id, run_id)
    assert await AgentWorker(queue, handler).run_once(asyncio.Event())
    assert calls == [run_id]
    assert await queue.lease_owner(user_id, run_id) is None
