"""扫描丢失租约的 Agent Run 并幂等恢复入队。"""

from __future__ import annotations

import asyncio
import logging
import signal
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime

from redis.exceptions import RedisError
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.core.metrics import AGENT_RECOVERY_TOTAL
from app.core.redis import redis_client
from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.safety_event import SafetySeverity
from app.observability import tracing
from app.services.agent.errors import AgentErrorCode
from app.services.agent.queue import AgentQueue
from app.services.agent.state_machine import RunStateMachine
from app.services.governance import dlq_service
from app.services.governance.flag_service import record_safety_event
from app.services.governance.gov_metrics import GOV_DLQ_TOTAL

logger = logging.getLogger(__name__)

RunningRunSource = Callable[[], AsyncIterator[tuple[uuid.UUID, uuid.UUID, AgentRunStatus]]]
RequeueRun = Callable[[uuid.UUID, uuid.UUID], Awaitable[None]]
WaitingBudgetSource = Callable[[], AsyncIterator[tuple[uuid.UUID, uuid.UUID]]]
ReleaseWaitingBudget = Callable[[uuid.UUID, uuid.UUID], Awaitable[bool]]


async def _list_running_runs() -> AsyncIterator[tuple[uuid.UUID, uuid.UUID, AgentRunStatus]]:
    """从 PostgreSQL 读取需要检查租约与队列的 Run。"""

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(AgentRun.user_id, AgentRun.id, AgentRun.status).where(
                AgentRun.status.in_([AgentRunStatus.running, AgentRunStatus.queued])
            )
        )
        for tenant_id, run_id, status in result.all():
            yield tenant_id, run_id, status


async def _release_waiting_budget(tenant_id: uuid.UUID, run_id: uuid.UUID) -> bool:
    """预算窗口重置后，waiting_budget 的 Run 复核预算并转回 queued。"""

    from app.models.user import User
    from app.services.governance import budget_service, flag_service, policy_service

    async with AsyncSessionLocal() as session:
        async with session.begin():
            result = await session.execute(
                select(AgentRun)
                .where(AgentRun.id == run_id, AgentRun.user_id == tenant_id)
                .with_for_update()
            )
            run = result.scalar_one_or_none()
            if run is None or run.status not in {
                AgentRunStatus.waiting_budget,
                AgentRunStatus.waiting_input,
            }:
                return False
            user = await session.get(User, run.user_id)
            if user is None or await flag_service.agent_paused(session, user):
                return False
            if run.reserved_tokens or run.reserved_cost_cny:
                return False
            try:
                policy = await policy_service.for_run(session, run)
            except ValueError:
                return False
            if run.status is AgentRunStatus.waiting_input:
                if run.error_message not in {
                    "AGENT_PAUSED",
                    "MODEL_DISABLED",
                    "MODEL_CIRCUIT_OPEN",
                    "MODEL_GRAY_EXCLUDED",
                    "MODEL_REGION_DENIED",
                }:
                    return False
                from app.services.governance import model_registry_service

                try:
                    await model_registry_service.check_model_available(session, run.model, user)
                    await model_registry_service.check_region(session, run.model, policy)
                except model_registry_service.ModelGovernanceError:
                    return False
            from app.services.governance import model_registry_service

            if run.model_prices is None:
                run.model_prices = await model_registry_service.price_for(
                    session, run.model, at=run.created_at
                ) or await model_registry_service.price_for(session, run.model)
            spec = model_registry_service.code_catalog(run.model)
            bound = spec.get("context_length") if spec else None
            if type(bound) is not int or bound <= 0:
                return False
            try:
                await budget_service.check_model_admission(
                    session, user, run, input_bound=bound, policy=policy, emit_events=False
                )
            except budget_service.BudgetExceededError:
                return False
            run.status = AgentRunStatus.queued
            # 预算或治理等待已经解除，重新入队时不能把过期的等待原因当诊断错误暴露。
            run.error_code = None
            run.error_message = None
    await AgentQueue(redis_client).enqueue(tenant_id, run_id, trace_context=run.trace_context)
    return True


async def _list_waiting_budget_runs() -> AsyncIterator[tuple[uuid.UUID, uuid.UUID]]:
    """列出 waiting_budget 的 Run。"""

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(AgentRun.user_id, AgentRun.id).where(
                or_(
                    AgentRun.status == AgentRunStatus.waiting_budget,
                    (AgentRun.status == AgentRunStatus.waiting_input)
                    & AgentRun.error_message.in_(
                        [
                            "AGENT_PAUSED",
                            "MODEL_DISABLED",
                            "MODEL_CIRCUIT_OPEN",
                            "MODEL_GRAY_EXCLUDED",
                            "MODEL_REGION_DENIED",
                        ]
                    ),
                )
            )
        )
        for tenant_id, run_id in result.all():
            yield tenant_id, run_id


async def _requeue_run(tenant_id: uuid.UUID, run_id: uuid.UUID) -> None:
    """锁定 Run，确认状态后迁移到 queued 并重新入队。

    重投超过上限的 Run 不再无限循环：置 failed、推入死信队列并落安全事件，
    副作用状态由人工对账处理。
    """

    async with AsyncSessionLocal() as session:
        async with session.begin():
            result = await session.execute(
                select(AgentRun)
                .where(AgentRun.id == run_id, AgentRun.user_id == tenant_id)
                .with_for_update()
            )
            run = result.scalar_one_or_none()
            if run is None or run.status not in {
                AgentRunStatus.running,
                AgentRunStatus.queued,
            }:
                return
            run.recovery_attempts += 1
            count = run.recovery_attempts
            if count > settings.agent_max_reenqueue:
                run.status = AgentRunStatus.failed
                run.error_code = AgentErrorCode.AGENT_REENQUEUE_EXCEEDED
                run.error_message = "重投次数超过上限，转入死信队列"
                await record_safety_event(
                    session,
                    kind="dlq",
                    severity=SafetySeverity.warning,
                    user_id=tenant_id,
                    subject_type="agent_run",
                    subject_id=str(run_id),
                    detail={"reenqueue": count},
                )
                GOV_DLQ_TOTAL.inc(reason="max_reenqueue")
                run.finished_at = datetime.now(UTC)
                run.dlq_note = (
                    "pending"
                    if await dlq_service.safe_to_retry(session, run)
                    else "manual_reconciliation"
                )
                return
            if run.status is AgentRunStatus.running:
                machine = RunStateMachine(run.status)
                run.status = machine.recover()
    await AgentQueue(redis_client).enqueue(tenant_id, run_id, trace_context=run.trace_context)


class RecoveryWorker:
    """独立恢复进程，处理 Worker 崩溃后的租约丢失。"""

    def __init__(
        self,
        queue: AgentQueue | None = None,
        *,
        list_running: RunningRunSource | None = None,
        requeue: RequeueRun | None = None,
        poll_interval: float = 5.0,
        list_waiting_budget: WaitingBudgetSource | None = None,
        release_waiting_budget: ReleaseWaitingBudget | None = None,
    ) -> None:
        self._queue = queue or AgentQueue()
        self._list_running = list_running or _list_running_runs
        self._requeue = requeue or _requeue_run
        self._poll_interval = poll_interval
        self._list_waiting_budget = list_waiting_budget or _list_waiting_budget_runs
        self._release_waiting_budget = release_waiting_budget or _release_waiting_budget

    async def recover_once(self) -> int:
        """恢复所有租约不存在且仍可执行的 Run，返回恢复数量。"""

        recovered = 0
        async for tenant_id, run_id in self._list_waiting_budget():
            if await self._release_waiting_budget(tenant_id, run_id):
                AGENT_RECOVERY_TOTAL.inc(reason="budget_released")
                recovered += 1
        for item in await self._queue.recover_inflight():
            await self._requeue(item.tenant_id, item.run_id)
            AGENT_RECOVERY_TOTAL.inc(reason="inflight")
            recovered += 1
        async for tenant_id, run_id, status in self._list_running():
            if await self._queue.lease_owner(tenant_id, run_id) is not None:
                continue
            if await self._queue.is_cancelled(tenant_id, run_id):
                continue
            if status is AgentRunStatus.queued and await self._queue.is_pending(tenant_id, run_id):
                continue
            if status not in {AgentRunStatus.running, AgentRunStatus.queued}:
                continue
            await self._requeue(tenant_id, run_id)
            AGENT_RECOVERY_TOTAL.inc(reason="lease_lost")
            recovered += 1
        return recovered

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        """周期性扫描租约丢失的 Run，直到收到停止信号。"""

        shutdown = stop_event or asyncio.Event()
        while not shutdown.is_set():
            await self.recover_once()
            async with AsyncSessionLocal() as session:
                try:
                    await dlq_service.publish_failed_runs(session)
                except (RedisError, OSError, SQLAlchemyError):
                    logger.exception("Dead-letter publication failed; database state retained")
            try:
                await asyncio.wait_for(shutdown.wait(), timeout=self._poll_interval)
            except TimeoutError:
                continue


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
    """启动独立恢复 worker 进程。"""

    from app.services.governance.heartbeat import start_heartbeat

    tracing.setup(service_name="yuanai-recovery-worker")
    await start_heartbeat("recovery_worker")
    stop_event = asyncio.Event()
    _install_signal_handlers(stop_event)
    try:
        await RecoveryWorker(AgentQueue(redis_client)).run(stop_event)
    finally:
        tracing.flush()


if __name__ == "__main__":
    asyncio.run(main())
