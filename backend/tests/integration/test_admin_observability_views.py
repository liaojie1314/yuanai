"""运营聚合使用数据库与 Redis 实际来源，不冒充 worker 进程内指标。"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentModelCall, AgentRun, AgentRunStatus
from app.models.assistant import Assistant
from app.models.safety_event import SafetyEvent
from app.models.user import User
from app.services.governance import usage_queries


async def test_overview_latency_and_cost_use_database_facts(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_auth_headers: dict[str, str],
) -> None:
    """完成运行用于成功率/分位时长；用量来自结算账本而非过时 Run 汇总。"""
    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="合成观测",
        default_model="deepseek-v4-flash",
    )
    db.add(assistant)
    await db.flush()
    start = datetime.now(UTC) - timedelta(minutes=10)
    runs = []
    for duration, status in (
        (10, AgentRunStatus.succeeded),
        (30, AgentRunStatus.failed),
        (None, AgentRunStatus.waiting_budget),
    ):
        run = AgentRun(
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            assistant_id=assistant.id,
            goal="private synthetic goal",
            model="deepseek-v4-flash",
            status=status,
            queued_at=start - timedelta(seconds=2),
            started_at=start if duration else None,
            finished_at=start + timedelta(seconds=duration) if duration else None,
            error_code="MODEL_FAILED" if status == AgentRunStatus.failed else None,
            estimated_cost_cny=99,
        )
        db.add(run)
        await db.flush()
        runs.append(run)
    db.add(
        AgentModelCall(
            run_id=runs[0].id,
            user_id=test_user.id,
            assistant_id=assistant.id,
            model_key="deepseek-v4-flash",
            tokens=20,
            cost_cny=Decimal("2.5"),
            settled=True,
        )
    )
    db.add(
        AgentModelCall(
            run_id=runs[1].id,
            user_id=test_user.id,
            assistant_id=assistant.id,
            model_key="deepseek-v4-flash",
            tokens=30,
            cost_cny=Decimal("4"),
            settled=False,
        )
    )
    db.add(SafetyEvent(kind="rate_limited", detail={"code": "TEST"}))
    await db.commit()
    response = await client.get("/api/v1/admin/overview", headers=operator_auth_headers)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["runs"]["successRate"] == 0.5
    assert data["latency"]["p50Seconds"] == pytest.approx(20)
    assert data["latency"]["p95Seconds"] == pytest.approx(29)
    assert data["latency"]["averageQueueSeconds"] == pytest.approx(2)
    assert data["tokens"] == 20
    assert data["estimatedCostCny"] == 2.5
    assert data["reservedCostCny"] == 4
    assert data["source"] == "database"
    assert data["waitingBudget"] == 1
    assert data["failureHotspots"] == [{"code": "MODEL_FAILED", "count": 1}]
    assert data["safetyEvents"] == [{"kind": "rate_limited", "count": 1}]
    assert "private synthetic goal" not in response.text
    costs = await client.get(
        "/api/v1/admin/usage/cost", params={"group_by": "assistant"}, headers=operator_auth_headers
    )
    assert costs.json()["rows"][0]["costCny"] == 2.5
    assert costs.json()["rows"][0]["label"] == "合成观测"
    await db.delete(runs[0])
    await db.commit()
    persisted = await usage_queries.user_usage(db, test_user.id, start)
    assert persisted["tokens"] == 20
    assert persisted["costCny"] == 2.5
    assert persisted["reservedCostCny"] == 4


async def test_health_reports_missing_workers_and_disk(
    client: AsyncClient,
    operator_auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """连接正常但消费者缺失时不能报告整体正常，并返回实际磁盘用量。"""
    monkeypatch.setattr(
        usage_queries,
        "queue_stats",
        AsyncMock(
            return_value={
                "available": True,
                "depth": 0,
                "processing": 0,
                "dlqDepth": 0,
                "oldestEnqueuedAt": None,
                "consumedPreviousMinute": None,
                "workerHeartbeats": {},
            }
        ),
    )
    response = await client.get("/api/v1/admin/system-health", headers=operator_auth_headers)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["db"] == "ok" and data["redis"] == "ok"
    assert data["status"] == "degraded"
    assert data["workers"]["agent_worker"] == "missing"
    assert data["disk"]["totalBytes"] > 0
    assert data["disk"]["freeBytes"] > 0


@pytest.mark.parametrize("path", ["/api/v1/admin/queues", "/api/v1/admin/system-health"])
async def test_queue_snapshot_bounds_a_hanging_redis_read(
    client: AsyncClient,
    operator_auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    """Redis 保持连接但不返回时，两类运营入口仍能有界报告不可用。"""
    import asyncio

    class HangingRedis:
        cancelled = False

        async def ping(self) -> bool:
            return True

        async def llen(self, _key: str) -> int:
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True
            return 0

    redis = HangingRedis()
    monkeypatch.setattr(usage_queries, "redis_client", redis)
    monkeypatch.setattr(usage_queries, "QUEUE_SNAPSHOT_TIMEOUT_SECONDS", 0.01, raising=False)
    response = await asyncio.wait_for(client.get(path, headers=operator_auth_headers), timeout=0.5)
    assert response.status_code == 200
    data = response.json()["data"]
    snapshot = data["queues"] if path.endswith("system-health") else data
    assert snapshot["available"] is False
    assert snapshot["depth"] is None
    assert snapshot["workerHeartbeats"] == {}
    assert redis.cancelled
