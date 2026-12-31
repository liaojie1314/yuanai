"""以隔离 Redis 键和真实数据库验证死信认领、故障恢复及副作用边界。"""

import json
import uuid
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.assistant import Assistant
from app.models.model_config import ModelConfig
from app.models.tool_runtime import ToolExecution, ToolExecutionStatus
from app.models.user import User
from app.services.agent.queue import AgentQueue
from app.services.governance import dlq_service


@pytest.fixture
async def dlq_redis(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Redis]:
    """所有 Redis 写入均限定自有前缀，不修改运行中的队列。"""
    client = Redis.from_url("redis://localhost:6379/1", decode_responses=True)
    prefix = f"test:admin-dlq:{uuid.uuid4()}"
    monkeypatch.setattr(dlq_service, "redis_client", client)
    monkeypatch.setattr(dlq_service, "DLQ_KEY", prefix + ":dlq")
    monkeypatch.setattr(dlq_service, "PROCESSING_KEY", prefix + ":processing")

    class IsolatedQueue(AgentQueue):
        """保留真实队列算法，只替换测试命名空间。"""

        @staticmethod
        def queue_key() -> str:
            return prefix + ":queue"

        @staticmethod
        def pending_key(tenant_id: uuid.UUID, run_id: uuid.UUID) -> str:
            return prefix + f":pending:{tenant_id}:{run_id}"

    monkeypatch.setattr(dlq_service, "AgentQueue", IsolatedQueue)
    try:
        yield client
    finally:
        keys = [key async for key in client.scan_iter(match=prefix + "*")]
        if keys:
            await client.delete(*keys)
        await client.aclose()


@pytest.fixture
async def failed_run(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> AgentRun:
    """合成已失败运行，没有付费请求或已知外部副作用。"""
    monkeypatch.setattr(settings, "agent_enabled", True)
    db.add(ModelConfig(model_key="deepseek-v4-flash", data_region="local"))
    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="死信测试",
        default_model="deepseek-v4-flash",
    )
    db.add(assistant)
    await db.flush()
    run = AgentRun(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        assistant_id=assistant.id,
        goal="synthetic goal",
        model="deepseek-v4-flash",
        status=AgentRunStatus.failed,
        error_code="AGENT_REENQUEUE_EXCEEDED",
        dlq_note="pending",
    )
    db.add(run)
    await db.commit()
    return run


async def _put(redis: Redis, run: AgentRun) -> tuple[str, str]:
    raw = json.dumps(
        {"user_id": str(run.user_id), "run_id": str(run.id), "error_code": run.error_code}
    )
    await redis.rpush(dlq_service.DLQ_KEY, raw)
    return dlq_service.entry_id(raw), raw


async def test_dlq_safe_retry_preserves_failure_and_enqueues_new_run(
    client: AsyncClient,
    db: AsyncSession,
    dlq_redis: Redis,
    failed_run: AgentRun,
    operator_auth_headers: dict[str, str],
) -> None:
    """生产恢复错误码可安全生成新 queued Run，原失败保持不变。"""
    identifier, _ = await _put(dlq_redis, failed_run)
    response = await client.post(
        f"/api/v1/admin/dlq/{identifier}/retry", headers=operator_auth_headers
    )
    assert response.status_code == 202, response.text
    replacement = await db.get(AgentRun, uuid.UUID(response.json()["retried"]))
    assert replacement is not None and replacement.id != failed_run.id
    assert replacement.status == AgentRunStatus.queued
    assert replacement.parent_run_id == failed_run.id
    await db.refresh(failed_run)
    assert failed_run.status == AgentRunStatus.failed
    assert failed_run.error_code == "AGENT_REENQUEUE_EXCEEDED"
    queue = dlq_service.AgentQueue(dlq_redis)
    item = await queue.dequeue(failed_run.user_id)
    assert item is not None and item.run_id == replacement.id
    assert await dlq_redis.llen(dlq_service.PROCESSING_KEY) == 0


@pytest.mark.parametrize("raw", ["not-json", '{"run_id":"wrong","user_id":"wrong"}'])
async def test_malformed_dead_letter_is_preserved(
    client: AsyncClient,
    dlq_redis: Redis,
    operator_auth_headers: dict[str, str],
    raw: str,
) -> None:
    """JSON 或 UUID 错误不永久弹出任务，列表仍可诊断原稳定 ID。"""
    await dlq_redis.rpush(dlq_service.DLQ_KEY, raw)
    identifier = dlq_service.entry_id(raw)
    response = await client.post(
        f"/api/v1/admin/dlq/{identifier}/retry", headers=operator_auth_headers
    )
    assert response.status_code == 409
    assert await dlq_redis.lrange(dlq_service.PROCESSING_KEY, 0, -1) == [raw]
    listed = await client.get("/api/v1/admin/dlq", headers=operator_auth_headers)
    assert listed.json()["items"] == [
        {"id": identifier, "runId": None, "errorCode": None, "retryCount": None, "state": "invalid"}
    ]


async def test_enqueue_failure_retries_same_durable_replacement(
    client: AsyncClient,
    db: AsyncSession,
    dlq_redis: Redis,
    failed_run: AgentRun,
    operator_auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """入队异常保留 processing 和数据库真源，重试不再创建第二个运行。"""
    identifier, raw = await _put(dlq_redis, failed_run)
    with monkeypatch.context() as scoped:
        scoped.setattr(
            dlq_service.AgentQueue, "enqueue", AsyncMock(side_effect=OSError("synthetic outage"))
        )
        response = await client.post(
            f"/api/v1/admin/dlq/{identifier}/retry", headers=operator_auth_headers
        )
    assert response.status_code == 503, response.text
    assert await dlq_redis.lrange(dlq_service.PROCESSING_KEY, 0, -1) == [raw]
    retried = await client.post(
        f"/api/v1/admin/dlq/{identifier}/retry", headers=operator_auth_headers
    )
    assert retried.status_code == 202, retried.text
    assert (
        await db.scalar(
            select(func.count())
            .select_from(AgentRun)
            .where(AgentRun.parent_run_id == failed_run.id)
        )
        == 1
    )
    assert await dlq_redis.llen(dlq_service.PROCESSING_KEY) == 0


async def test_unknown_side_effect_stays_manual_and_cannot_replay(
    client: AsyncClient,
    db: AsyncSession,
    dlq_redis: Redis,
    failed_run: AgentRun,
    operator_auth_headers: dict[str, str],
) -> None:
    """外部副作用未知不能自动重放，也不能通过人工登记强制成功。"""
    db.add(
        ToolExecution(
            user_id=failed_run.user_id,
            tenant_id=failed_run.tenant_id,
            run_id=failed_run.id,
            tool_name="calculate",
            tool_version="1.0.0",
            execution_location="cloud",
            risk_level="write",
            side_effect="external_write",
            arguments_hash="a" * 64,
            status=ToolExecutionStatus.failed,
        )
    )
    await db.commit()
    identifier, raw = await _put(dlq_redis, failed_run)
    response = await client.post(
        f"/api/v1/admin/dlq/{identifier}/retry", headers=operator_auth_headers
    )
    assert response.status_code == 409
    await db.refresh(failed_run)
    assert failed_run.dlq_note == "manual_reconciliation"
    manual = await client.post(
        f"/api/v1/admin/dlq/{identifier}/manual-reconciliation",
        json={"note": "合成对账记录"},
        headers=operator_auth_headers,
    )
    assert manual.status_code == 202
    assert (
        await client.post(f"/api/v1/admin/dlq/{identifier}/retry", headers=operator_auth_headers)
    ).status_code == 409
    assert await dlq_redis.lrange(dlq_service.PROCESSING_KEY, 0, -1) == [raw]
    assert (
        await db.scalar(
            select(func.count())
            .select_from(AgentRun)
            .where(AgentRun.parent_run_id == failed_run.id)
        )
        == 0
    )


async def test_database_failed_run_rebuilds_dead_letter_after_redis_loss(
    db: AsyncSession,
    dlq_redis: Redis,
    failed_run: AgentRun,
) -> None:
    """恢复失败先持久化，Redis 丢失后重建且重复扫描不重复发布。"""
    assert await dlq_service.publish_failed_runs(db) == 1
    assert await dlq_service.publish_failed_runs(db) == 0
    await dlq_redis.delete(dlq_service.DLQ_KEY, f"{dlq_service.DLQ_KEY}:published:{failed_run.id}")
    assert await dlq_service.publish_failed_runs(db) == 1
    assert await dlq_redis.llen(dlq_service.DLQ_KEY) == 1


async def test_expired_claim_can_be_recovered_without_duplicate(
    client: AsyncClient,
    dlq_redis: Redis,
    failed_run: AgentRun,
    operator_auth_headers: dict[str, str],
) -> None:
    """模拟处理进程退出：processing 未 ACK，租约到期后仍能恢复。"""
    identifier, raw = await _put(dlq_redis, failed_run)
    _, lock_key, _ = await dlq_service._claim(identifier)
    assert await dlq_redis.lrange(dlq_service.PROCESSING_KEY, 0, -1) == [raw]
    await dlq_redis.delete(lock_key)
    response = await client.post(
        f"/api/v1/admin/dlq/{identifier}/retry", headers=operator_auth_headers
    )
    assert response.status_code == 202, response.text
    assert await dlq_redis.llen(dlq_service.PROCESSING_KEY) == 0


async def test_user_idempotency_key_cannot_impersonate_admin_retry(
    client: AsyncClient,
    db: AsyncSession,
    dlq_redis: Redis,
    failed_run: AgentRun,
    operator_auth_headers: dict[str, str],
) -> None:
    """用户可自定义幂等键，但不能借同名键劫持运营重试目标。"""
    db.add(
        AgentRun(
            user_id=failed_run.user_id,
            tenant_id=failed_run.tenant_id,
            assistant_id=failed_run.assistant_id,
            goal="another task",
            model=failed_run.model,
            status=AgentRunStatus.queued,
            idempotency_key=f"admin-dlq:{failed_run.id}",
        )
    )
    await db.commit()
    identifier, raw = await _put(dlq_redis, failed_run)
    response = await client.post(
        f"/api/v1/admin/dlq/{identifier}/retry", headers=operator_auth_headers
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "DLQ_IDEMPOTENCY_CONFLICT"
    assert await dlq_redis.lrange(dlq_service.PROCESSING_KEY, 0, -1) == [raw]


async def test_recovery_exhaustion_survives_redis_publication_failure(
    db: AsyncSession,
    dlq_redis: Redis,
    failed_run: AgentRun,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """恢复超限在数据库提交，后续 Redis 发布失败也不会丢失待投递死信。"""
    from app.workers import recovery_worker
    from tests.conftest import TestSessionLocal

    failed_run.status = AgentRunStatus.running
    failed_run.error_code = None
    failed_run.dlq_note = None
    await db.commit()
    monkeypatch.setattr(settings, "agent_max_reenqueue", 0)
    monkeypatch.setattr(recovery_worker, "AsyncSessionLocal", TestSessionLocal)
    await recovery_worker._requeue_run(failed_run.user_id, failed_run.id)
    await db.refresh(failed_run)
    assert failed_run.status == AgentRunStatus.failed
    assert failed_run.recovery_attempts == 1
    assert failed_run.dlq_note == "pending"
    with monkeypatch.context() as scoped:
        scoped.setattr(dlq_redis, "eval", AsyncMock(side_effect=OSError("synthetic outage")))
        with pytest.raises(OSError):
            await dlq_service.publish_failed_runs(db)
    await db.refresh(failed_run)
    assert failed_run.dlq_note == "pending"
    assert await dlq_service.publish_failed_runs(db) == 1
    listed = await dlq_service.list_entries(db)
    assert listed.items[0].retry_count == 1


async def test_dead_letter_user_namespace_must_match_run(
    client: AsyncClient,
    dlq_redis: Redis,
    failed_run: AgentRun,
    operator_auth_headers: dict[str, str],
) -> None:
    """载荷的用户命名空间与运行归属不一致时返回 404 并保留原消息。"""
    raw = json.dumps(
        {
            "user_id": str(uuid.uuid4()),
            "run_id": str(failed_run.id),
            "error_code": "AGENT_REENQUEUE_EXCEEDED",
        }
    )
    await dlq_redis.rpush(dlq_service.DLQ_KEY, raw)
    identifier = dlq_service.entry_id(raw)
    response = await client.post(
        f"/api/v1/admin/dlq/{identifier}/retry", headers=operator_auth_headers
    )
    assert response.status_code == 404
    assert await dlq_redis.lrange(dlq_service.PROCESSING_KEY, 0, -1) == [raw]


async def test_unsettled_reservation_cannot_auto_retry(
    client: AsyncClient,
    db: AsyncSession,
    dlq_redis: Redis,
    failed_run: AgentRun,
    operator_auth_headers: dict[str, str],
) -> None:
    """未结算预留不能因错误码看似安全而重新扣费。"""
    failed_run.reserved_tokens = 10
    await db.commit()
    identifier, _ = await _put(dlq_redis, failed_run)
    response = await client.post(
        f"/api/v1/admin/dlq/{identifier}/retry", headers=operator_auth_headers
    )
    assert response.status_code == 409
    await db.refresh(failed_run)
    assert failed_run.reserved_tokens == 10
    assert failed_run.dlq_note == "manual_reconciliation"
