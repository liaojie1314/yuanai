"""独立 Agent worker：从 Redis 取 Run、持有租约并响应取消。"""

from __future__ import annotations

import asyncio
import logging
import signal
import uuid
from collections.abc import Awaitable, Callable

from opentelemetry import context as otel_context
from opentelemetry import trace
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.database import AsyncSessionLocal
from app.core.redis import redis_client
from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.approval import ApprovalRequest, ApprovalStatus
from app.models.assistant import Assistant
from app.models.persona import AssistantPersona
from app.models.user import User
from app.observability.tracing import extract_queue_context, flush
from app.observability.tracing import setup as setup_tracing
from app.services.agent.coordinator import AgentCoordinator, CoordinatorBudget
from app.services.agent.event_service import EventStore
from app.services.agent.queue import (
    LEASE_RENEW_INTERVAL_SECONDS,
    AgentQueue,
    QueueItem,
)
from app.services.memory_queue import enqueue_extraction
from app.services.persona_service import build_persona_fragment
from app.tools.builtin import build_phase6_registry

logger = logging.getLogger(__name__)

RunHandler = Callable[[QueueItem, "CancellationToken"], Awaitable[None]]


class CancellationToken:
    """提供 Redis 取消令牌与 Worker 停止信号的统一检查。"""

    def __init__(
        self,
        queue: AgentQueue,
        item: QueueItem,
        stop_event: asyncio.Event,
    ) -> None:
        self._queue = queue
        self._item = item
        self._stop_event = stop_event
        self._lease_lost = asyncio.Event()

    async def is_cancelled(self) -> bool:
        """返回 Run 是否应停止后续执行。"""

        if self._stop_event.is_set() or self._lease_lost.is_set():
            return True
        return await self._queue.is_cancelled(self._item.tenant_id, self._item.run_id)

    def mark_lease_lost(self) -> None:
        """标记租约丢失，阻止协调器继续发起副作用操作。"""

        self._lease_lost.set()

    async def raise_if_cancelled(self) -> None:
        """在取消时抛出稳定的 Worker 取消异常。"""

        if await self.is_cancelled():
            raise AgentRunCancelledError("Agent Run was cancelled")


class AgentRunCancelledError(RuntimeError):
    """表示 Agent Run 已取消或 Worker 正在关闭。"""


async def execute_agent_run(item: QueueItem, token: CancellationToken) -> None:
    """在队列项携带的 trace 上下文中执行一次有界 Agent 任务。

    ``trace_context`` 存在时恢复 W3C 链路（agent.run 等子 span 串联到入队侧）；
    旧负载无该字段时完全 no-op。
    """

    context = extract_queue_context(item.trace_context)
    attached = otel_context.attach(context)
    try:
        with trace.get_tracer(__name__).start_as_current_span(
            "worker.execute", attributes={"run_id": str(item.run_id)}
        ):
            await _execute_agent_run(item, token)
    finally:
        otel_context.detach(attached)


async def _execute_agent_run(item: QueueItem, token: CancellationToken) -> None:
    """加载租户 Run 并通过 AgentCoordinator 执行一次有界 Agent 任务。"""

    async with AsyncSessionLocal() as db:
        run = await db.scalar(
            select(AgentRun)
            .options(selectinload(AgentRun.steps))
            .where(
                AgentRun.id == item.run_id,
                AgentRun.user_id == item.tenant_id,
            )
        )
        if run is None:
            logger.warning("Agent Run %s no longer exists", item.run_id)
            return
        assistant = await db.scalar(
            select(Assistant).where(
                Assistant.id == run.assistant_id,
                Assistant.user_id == item.tenant_id,
            )
        )
        if assistant is None:
            run.error_code = "ASSISTANT_NOT_FOUND"
            run.error_message = "Agent assistant is unavailable"
            await db.commit()
            return
        user = await db.get(User, run.user_id)
        if user is None:
            run.error_code = "USER_NOT_FOUND"
            run.error_message = "Run owner no longer exists"
            await db.commit()
            return
        from decimal import Decimal

        from app.core.config import settings

        max_tokens = settings.agent_default_max_tokens
        max_cost_cny = Decimal(str(settings.agent_default_max_cost_cny))
        max_duration = float(settings.agent_default_max_duration_seconds)
        coordinator = AgentCoordinator(
            tool_registry=build_phase6_registry(),
            event_store=EventStore(queue=AgentQueue(redis_client)),
            budget=CoordinatorBudget(
                max_tokens=max_tokens,
                max_cost_cny=max_cost_cny,
                max_duration_seconds=max_duration,
            ),
        )
        approval = await db.scalar(
            select(ApprovalRequest)
            .where(
                ApprovalRequest.run_id == run.id,
                ApprovalRequest.user_id == item.tenant_id,
                ApprovalRequest.status == ApprovalStatus.approved,
            )
            .order_by(ApprovalRequest.decided_at.desc())
        )
        persona = await db.scalar(
            select(AssistantPersona).where(AssistantPersona.assistant_id == assistant.id)
        )
        await coordinator.run(
            run,
            db=db,
            user_instructions=assistant.instructions,
            persona_fragment=build_persona_fragment(persona),
            cancellation=token.is_cancelled,
            approval_id=approval.id if approval is not None else None,
        )
        await db.commit()
        # 抽取必须在 Run 事务提交之后投递：记忆是旁路能力，不能回滚或拖慢主链路。
        if run.status is AgentRunStatus.succeeded:
            await enqueue_extraction(user_id=item.tenant_id, run_id=run.id)


class AgentWorker:
    """在独立进程中消费 Agent Run，并保证租约续期和释放。"""

    def __init__(
        self,
        queue: AgentQueue | None = None,
        handler: RunHandler | None = None,
        *,
        worker_id: str | None = None,
        poll_interval: float = 1.0,
        renewal_interval: float = LEASE_RENEW_INTERVAL_SECONDS,
    ) -> None:
        self._queue = queue or AgentQueue()
        self._handler = handler or execute_agent_run
        self._worker_id = worker_id or str(uuid.uuid4())
        self._poll_interval = poll_interval
        self._renewal_interval = renewal_interval

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        """持续消费队列，直到收到停止信号。"""

        shutdown = stop_event or asyncio.Event()
        while not shutdown.is_set():
            processed = await self.run_once(shutdown)
            if processed:
                continue
            try:
                await asyncio.wait_for(shutdown.wait(), timeout=self._poll_interval)
            except TimeoutError:
                continue

    async def run_once(self, stop_event: asyncio.Event) -> bool:
        """消费并处理一个队列项，返回是否实际取得了队列项。"""

        item = await self._queue.dequeue()
        if item is None:
            return False
        if stop_event.is_set() or await self._queue.is_cancelled(item.tenant_id, item.run_id):
            await self._queue.acknowledge(item)
            return True
        acquired = await self._queue.acquire_lease(item.tenant_id, item.run_id, self._worker_id)
        if not acquired:
            await self._queue.acknowledge(item)
            return True

        await self._queue.acknowledge(item)

        token = CancellationToken(self._queue, item, stop_event)
        finished = asyncio.Event()
        renewal = asyncio.create_task(
            self._renew_lease(item, token, finished), name=f"agent-lease-renew-{item.run_id}"
        )
        try:
            await token.raise_if_cancelled()
            try:
                await self._queue.record_consumption()
            except (RedisError, OSError):
                logger.warning("Agent consumption telemetry unavailable", exc_info=True)
            await self._handler(item, token)
        except AgentRunCancelledError:
            logger.info("Agent Run %s cancelled", item.run_id)
        except Exception:
            # 单个队列项失效（如 Run 记录已随用户删除）不能毒死 worker 进程；
            # 记录后继续消费后续队列项。
            logger.exception("Agent Run %s processing failed", item.run_id)
        finally:
            finished.set()
            renewal.cancel()
            try:
                await renewal
            except asyncio.CancelledError:
                pass
            await self._queue.release_lease(item.tenant_id, item.run_id, self._worker_id)
        return True

    async def _renew_lease(
        self,
        item: QueueItem,
        token: CancellationToken,
        finished: asyncio.Event,
    ) -> None:
        """每 20 秒续租，租约丢失时让当前处理自然停止。"""

        while not finished.is_set():
            try:
                await asyncio.wait_for(finished.wait(), timeout=self._renewal_interval)
            except TimeoutError:
                renewed = await self._queue.renew_lease(
                    item.tenant_id, item.run_id, self._worker_id
                )
                if not renewed:
                    token.mark_lease_lost()
                    logger.warning("Agent Run %s lease lost", item.run_id)
                    return


def _install_signal_handlers(stop_event: asyncio.Event) -> None:
    """在支持的事件循环中安装安全关闭信号。"""

    loop = asyncio.get_running_loop()
    for name in ("SIGINT", "SIGTERM"):
        signal_name = getattr(signal, name, None)
        if signal_name is None:
            continue
        try:
            loop.add_signal_handler(signal_name, stop_event.set)
        except (NotImplementedError, RuntimeError, ValueError):
            continue


async def main() -> None:
    """启动独立 Agent worker 进程。

    与 API 进程一致：未配置 OTLP 端点时追踪 no-op；配置了端点时 worker 侧
    也初始化 provider，续链后的 agent.run span 才能真正导出。
    """

    from app.services.governance.heartbeat import start_heartbeat

    setup_tracing(service_name="yuanai-agent-worker")
    await start_heartbeat("agent_worker")
    stop_event = asyncio.Event()
    _install_signal_handlers(stop_event)
    try:
        await AgentWorker(AgentQueue(redis_client)).run(stop_event)
    finally:
        flush()


if __name__ == "__main__":
    asyncio.run(main())
