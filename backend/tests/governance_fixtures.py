"""治理回归专用合成模型；不修改任何真实 Provider 的区域声明。"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.model_config import ModelConfig
from app.services.governance import model_registry_service
from app.tools.contracts import ToolSpec
from app.tools.registry import ToolRegistry


@pytest.fixture(autouse=True)
async def synthetic_runtime_model(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    """仅供显式导入该 fixture 的模块使用已知本地合成模型。"""
    monkeypatch.setattr(
        model_registry_service,
        "AVAILABLE_MODELS",
        [
            *model_registry_service.AVAILABLE_MODELS,
            {"id": "runtime-test-model", "context_length": 128000},
            {"id": "runtime-test-large-model", "context_length": 512000},
        ],
    )
    db.add(ModelConfig(model_key="runtime-test-model", data_region="local"))
    db.add(ModelConfig(model_key="runtime-test-large-model", data_region="local"))
    await db.commit()


@pytest.fixture(autouse=True)
def synthetic_node_region(monkeypatch: pytest.MonkeyPatch) -> None:
    """协议用例只收发合成消息，用合成本地工具描述替代真实浏览器目标。"""
    original = ToolRegistry.get_spec

    def get_spec(registry: ToolRegistry, name: str) -> ToolSpec:
        spec = original(registry, name)
        if name == "browser_open_url":
            return spec.model_copy(update={"data_region": "local"})
        return spec

    monkeypatch.setattr(ToolRegistry, "get_spec", get_spec)


@pytest.fixture(autouse=True)
def synthetic_mcp_region(monkeypatch: pytest.MonkeyPatch) -> None:
    """MockTransport MCP 在进程内处理数据，显式使用合成本地地区。"""
    from app.services import tool_runtime_service

    class LocalTransportSpec(ToolSpec):
        data_region: str | None = "local"

    monkeypatch.setattr(tool_runtime_service, "ToolSpec", LocalTransportSpec)
