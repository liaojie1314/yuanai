"""运营真实 API 与 Redis 统计回归，只使用隔离数据库和自有 Redis 键。"""

import uuid
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tool_runtime import (
    ExecutionNode,
    ExecutionNodeStatus,
    ToolExecution,
    ToolExecutionStatus,
)
from app.models.user import User
from app.services.governance import usage_queries


class ScopedRedis:
    """给现有固定队列键加测试命名空间，保留真实异步 Redis 返回值。"""

    def __init__(self, client: Redis, prefix: str) -> None:
        self.client = client
        self.prefix = prefix

    async def llen(self, key: str) -> int:
        """查询真实队列深度。"""
        return await self.client.llen(self.prefix + key)

    async def lindex(self, key: str, index: int) -> str | None:
        """读取真实队列项。"""
        return await self.client.lindex(self.prefix + key, index)

    async def get(self, key: str) -> str | None:
        """读取自有统计键。"""
        return await self.client.get(self.prefix + key)

    async def scan_iter(self, *, match: str):
        """仅扫描自有键并还原服务所见的相对键。"""
        async for key in self.client.scan_iter(match=self.prefix + match):
            yield key.removeprefix(self.prefix)


async def test_queue_stats_reads_real_nonempty_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    """非空 Redis 不能被异步调用误用吞成正常零。"""
    import json

    client = Redis.from_url("redis://localhost:6379/1", decode_responses=True)
    prefix = f"test:admin-ops:{uuid.uuid4()}:"
    scoped = ScopedRedis(client, prefix)
    now = datetime.now(UTC).isoformat()
    try:
        await client.rpush(
            prefix + "agent:queue", json.dumps({"run_id": str(uuid.uuid4()), "enqueued_at": now})
        )
        await client.rpush(prefix + "agent:queue", "{}")
        await client.rpush(prefix + "agent:processing", "processing")
        await client.rpush(prefix + "agent:dlq", "dlq")
        await client.set(prefix + "worker:heartbeat:agent_worker", now, ex=60)
        minute = int(datetime.now(UTC).timestamp()) // 60 - 1
        await client.set(prefix + f"agent:consumed:{minute}", "3", ex=180)
        monkeypatch.setattr(usage_queries, "redis_client", scoped)
        stats = await usage_queries.queue_stats()
        assert stats["depth"] == 2
        assert stats["consumedPreviousMinute"] == 3
        assert stats["processing"] == 1
        assert stats["dlqDepth"] == 1
        assert stats["oldestEnqueuedAt"] == now
        assert stats["workerHeartbeats"]["agent_worker"] == now
        await client.delete(prefix + f"agent:consumed:{minute}")
        assert (await usage_queries.queue_stats())["consumedPreviousMinute"] is None
    finally:
        keys = [key async for key in client.scan_iter(match=prefix + "*")]
        if keys:
            await client.delete(*keys)
        await client.aclose()


async def test_admin_automations_empty_real_database(
    client: AsyncClient,
    operator_auth_headers: dict[str, str],
) -> None:
    """自动化查询即使空库也必须合法构造 SQL。"""
    response = await client.get("/api/v1/admin/automations", headers=operator_auth_headers)
    assert response.status_code == 200, response.text
    assert response.json()["automations"] == []


async def test_admin_node_revoke_uses_complete_protocol_cleanup(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_auth_headers: dict[str, str],
) -> None:
    """后台撤销必须改变令牌版本、清配对并取消等待节点执行。"""
    node = ExecutionNode(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="合成节点",
        platform="linux",
        app_version="0.2.0",
        status=ExecutionNodeStatus.online,
        token_version=5,
        pairing_code_hash="a" * 64,
    )
    db.add(node)
    await db.flush()
    execution = ToolExecution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        node_id=node.id,
        tool_name="read_file",
        tool_version="1.0.0",
        execution_location="desktop",
        risk_level="read",
        side_effect="none",
        arguments_hash="a" * 64,
        status=ToolExecutionStatus.waiting,
    )
    db.add(execution)
    await db.commit()
    response = await client.post(
        f"/api/v1/admin/nodes/{node.id}/revoke", headers=operator_auth_headers
    )
    assert response.status_code == 204
    await db.refresh(node)
    await db.refresh(execution)
    assert node.token_version == 6
    assert node.pairing_code_hash is None
    assert execution.status == ToolExecutionStatus.cancelled


async def test_queue_stats_failure_is_not_healthy_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    """Redis 不可用必须显式缺失，不能把运营故障折成零。"""
    from unittest.mock import AsyncMock

    failed = AsyncMock(side_effect=OSError("synthetic Redis outage"))
    monkeypatch.setattr(usage_queries.redis_client, "llen", failed)
    stats = await usage_queries.queue_stats()
    assert stats["available"] is False
    assert stats["depth"] is None
    assert stats["consumedPreviousMinute"] is None


async def test_worker_heartbeat_has_real_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    """常驻 worker 共享的生产心跳写入真实 Redis 并设置到期时间。"""
    from app.services.governance import heartbeat

    redis = Redis.from_url("redis://localhost:6379/1", decode_responses=True)
    name = f"test-admin-heartbeat-{uuid.uuid4()}"
    key = f"worker:heartbeat:{name}"
    try:
        monkeypatch.setattr(heartbeat, "redis_client", redis)
        await heartbeat.beat_once(name)
        assert await redis.get(key)
        assert 0 < await redis.ttl(key) <= 60
    finally:
        await redis.delete(key)
        await redis.aclose()


async def test_admin_automations_aggregates_real_success_and_failure(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    auth_headers: dict[str, str],
    operator_auth_headers: dict[str, str],
) -> None:
    """自动化在非空数据库中区分成功与失败，不泄漏目标正文。"""
    from app.models.agent_run import AgentRun, AgentRunStatus
    from app.models.assistant import Assistant
    from app.models.automation import Automation, AutomationRun

    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="合成助理",
        default_model="deepseek-v4-flash",
    )
    db.add(assistant)
    await db.flush()
    automation = Automation(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        assistant_id=assistant.id,
        name="合成自动化",
        goal="private synthetic goal",
        timezone="UTC",
    )
    db.add(automation)
    await db.flush()
    for index, status in enumerate((AgentRunStatus.succeeded, AgentRunStatus.failed)):
        run = AgentRun(
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            assistant_id=assistant.id,
            model="deepseek-v4-flash",
            goal="private synthetic goal",
            status=status,
        )
        db.add(run)
        await db.flush()
        db.add(
            AutomationRun(
                automation_id=automation.id,
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                agent_run_id=run.id,
                occurrence_key=str(index),
                scheduled_for=datetime.now(UTC),
            )
        )
    await db.commit()
    response = await client.get("/api/v1/admin/automations", headers=operator_auth_headers)
    assert response.status_code == 200, response.text
    row = response.json()["automations"][0]
    assert row["runs"] == 2
    assert row["succeeded"] == 1
    assert "private synthetic goal" not in response.text
