"""运行时数据地区采用默认本地策略，未知目的地区始终拒绝。"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.model_config import ModelConfig
from app.models.user import User
from app.services.governance import model_registry_service, policy_service
from app.tools.contracts import ToolRisk, ToolSpec


@pytest.mark.parametrize("region", [None, "overseas", "local"])
async def test_default_model_region_is_local_only(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch, region: str | None
) -> None:
    """合成模型只有可信配置为本地时才通过缺省策略。"""
    monkeypatch.setattr(model_registry_service, "AVAILABLE_MODELS", [{"id": "region-fixture"}])
    db.add(ModelConfig(model_key="region-fixture", data_region=region))
    await db.commit()
    if region == "local":
        assert await model_registry_service.resolve_model(db, "region-fixture", test_user) == (
            "region-fixture",
            None,
        )
    else:
        with pytest.raises(
            model_registry_service.ModelGovernanceError, match="MODEL_REGION_DENIED"
        ):
            await model_registry_service.resolve_model(db, "region-fixture", test_user)


async def test_known_model_region_needs_explicit_allowance(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """已知远端地区只按显式允许策略执行，不推断为本地。"""
    monkeypatch.setattr(model_registry_service, "AVAILABLE_MODELS", [{"id": "remote-fixture"}])
    config = ModelConfig(model_key="remote-fixture", data_region="eu-test")
    db.add(config)
    await db.commit()
    policy = policy_service.EffectivePolicy({"allowed_data_regions": ["eu-test"]})
    assert await model_registry_service.resolve_model(
        db, "remote-fixture", test_user, policy=policy
    ) == ("remote-fixture", None)
    config.data_region = None
    await db.commit()
    with pytest.raises(model_registry_service.ModelGovernanceError, match="MODEL_REGION_DENIED"):
        await model_registry_service.resolve_model(db, "remote-fixture", test_user, policy=policy)


@pytest.mark.parametrize("location", ["cloud", "desktop", "mcp_remote"])
def test_unknown_tool_region_is_denied_regardless_of_worker_location(location: str) -> None:
    """运行进程位置不能证明工具向外发送数据的目的地区。"""
    spec = ToolSpec(
        name="unknown_destination",
        description="合成网络工具",
        input_schema={"type": "object"},
        risk_level=ToolRisk.read,
        execution_location="cloud",
    )
    assert policy_service.tool_decision(
        spec, policy_service.EffectivePolicy({}), execution_location=location
    ) == (False, "DATA_REGION_UNKNOWN")


def test_pure_local_tool_declares_trusted_region() -> None:
    """代码内明确本地计算的工具可执行，地区受下层允许列表继续收紧。"""
    from app.tools.builtin.calculate import CALCULATE_SPEC

    assert CALCULATE_SPEC.data_region == "local"
    assert policy_service.tool_decision(CALCULATE_SPEC, policy_service.EffectivePolicy({})) == (
        True,
        None,
    )
    assert policy_service.tool_decision(
        CALCULATE_SPEC, policy_service.EffectivePolicy({"allowed_data_regions": []})
    ) == (False, "DATA_REGION_DENIED")
