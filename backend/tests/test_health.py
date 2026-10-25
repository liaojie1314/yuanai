"""健康检查接口测试 — 组件探活结构断言。"""

from __future__ import annotations

from collections.abc import AsyncGenerator

import pytest
from httpx import AsyncClient

import app.main as main_module
from tests.unit.test_agent_metrics import PHASE5_METRIC_NAMES


@pytest.fixture(autouse=True)
async def _dispose_app_engine_pool() -> AsyncGenerator[None, None]:
    """每个用例后清空 app engine 连接池。

    /health 用的生产 engine 带 Pool，连接绑定创建它的事件循环；pytest-asyncio
    每个用例新建循环，池中残留连接会让下个用例报 "attached to a different loop"
    而误判 db=fail。
    """
    yield
    dispose = getattr(main_module.engine, "dispose", None)
    if callable(dispose):
        await dispose()


@pytest.fixture
def fake_redis_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    """用可控的 ping 结果替换 /health 依赖的 redis client，避免测试依赖真实 Redis。"""

    class _PongRedis:
        async def ping(self) -> bool:
            return True

    monkeypatch.setattr(main_module, "redis_client", _PongRedis())


async def test_health_reports_ok_components(client: AsyncClient, fake_redis_ok: None) -> None:
    """DB 与 Redis 都可达时返回 ok 与逐组件状态。"""

    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "components": {"db": "ok", "redis": "ok"}}


async def test_health_reports_degraded_when_redis_fails(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """停 Redis 场景：组件如实标 fail，状态 degraded，HTTP 仍是 200。"""

    class _BrokenRedis:
        async def ping(self) -> bool:
            raise RuntimeError("redis is down")

    monkeypatch.setattr(main_module, "redis_client", _BrokenRedis())

    response = await client.get("/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["components"]["db"] == "ok"
    assert data["components"]["redis"] == "fail"


async def test_health_reports_degraded_when_db_fails(
    client: AsyncClient, fake_redis_ok: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DB 不可达时同样 degraded，且不影响 Redis 组件的判定。"""

    class _BrokenEngine:
        def connect(self) -> object:
            raise RuntimeError("db is down")

    monkeypatch.setattr(main_module, "engine", _BrokenEngine())

    response = await client.get("/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["components"]["db"] == "fail"
    assert data["components"]["redis"] == "ok"


async def test_metrics_exposes_phase5_agent_metrics(client: AsyncClient) -> None:
    """/metrics 以 Prometheus 文本格式暴露 8 个具名指标，且无需认证。"""

    response = await client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    for name in PHASE5_METRIC_NAMES:
        assert f"# TYPE {name} " in response.text


async def test_docs_available(client: AsyncClient) -> None:
    response = await client.get("/docs")
    assert response.status_code == 200


async def test_openapi_schema(client: AsyncClient) -> None:
    response = await client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"] == "yuanai API"
    # 确认所有路由都已注册
    paths = schema["paths"]
    assert "/api/v1/auth/register" in paths
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/chat/conversations" in paths
    assert "/api/v1/chat/stream" in paths
    assert "/api/v1/models" in paths
