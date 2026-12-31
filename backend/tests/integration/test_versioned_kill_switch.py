"""节点版本定向熔断必须消费持久节点版本。"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.feature_flag import FeatureFlag
from app.models.user import User
from app.services.governance import flag_service
from app.services.tool_runtime_service import ToolRuntimeError, ToolRuntimeService
from tests.governance_fixtures import synthetic_node_region  # noqa: F401
from tests.unit.test_execution_node_protocol import _registered_node


@pytest.mark.parametrize("target", ["node", "tool"])
@pytest.mark.parametrize("matches", [True, False])
async def test_versioned_node_offer_and_accept(
    db: AsyncSession, test_user: User, target: str, matches: bool
) -> None:
    """相同版本条件在offer与accepted边界一致；未命中版本仍可执行。"""
    service = ToolRuntimeService()
    node, _, _ = await _registered_node(service, db, test_user, capabilities=["browser_open_url"])
    execution = await service.create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="browser_open_url",
        arguments={"url": "https://example.com"},
        execution_location="desktop",
        node_id=node.id,
        db=db,
    )
    await db.commit()
    key = f"node.{node.id}.disabled" if target == "node" else "tool.browser_open_url.disabled"
    await flag_service.upsert_flag(
        db, key, enabled=True, client_versions=["<1.0.0" if matches else ">=99.0.0"]
    )
    await db.commit()
    if matches:
        with pytest.raises(ToolRuntimeError, match="NODE_KILLED|TOOL_KILLED"):
            await service.apply_node_message(
                node, {"type": "accepted", "execution_id": str(execution.id)}, db=db
            )
        assert await service.list_node_messages(node, db=db) == []
    else:
        assert (await service.list_node_messages(node, db=db))[0][1]["type"] == "job_offer"
        assert (
            await service.apply_node_message(
                node, {"type": "accepted", "execution_id": str(execution.id)}, db=db
            )
        )["type"] == "accepted_ack"


@pytest.mark.parametrize(
    "key", ["model.agnes-2.5-flash.disabled", "tool.web_search.disabled", "agent.paused"]
)
async def test_unsupported_version_conditions_are_rejected(db: AsyncSession, key: str) -> None:
    """没有可信节点版本来源的执行入口不能保存静默失效的版本条件。"""
    with pytest.raises(ValueError, match="FLAG_CLIENT_VERSION_UNSUPPORTED"):
        await flag_service.upsert_flag(db, key, enabled=True, client_versions=["<1.0.0"])


@pytest.mark.parametrize("version", [None, "unparseable"])
async def test_legacy_kill_switch_without_trusted_version_fails_closed(
    db: AsyncSession, test_user: User, version: str | None
) -> None:
    """已有不受支持的旧配置不能因缺版本被解释成允许执行。"""
    db.add(
        FeatureFlag(key="model.agnes-2.5-flash.disabled", enabled=True, client_versions=["<1.0.0"])
    )
    await db.commit()
    assert await flag_service.enabled(db, "model.agnes-2.5-flash.disabled", test_user, version)


async def test_unsupported_flag_version_maps_to_422(db: AsyncSession, test_user: User) -> None:
    """管理路由把不支持的版本条件映射为稳定客户端错误。"""
    from fastapi import HTTPException

    from app.api.v1.admin.flags import FlagPatchRequest, put_flag

    with pytest.raises(HTTPException) as error:
        await put_flag(
            "model.agnes-2.5-flash.disabled",
            FlagPatchRequest(enabled=True, client_versions=["<1.0.0"]),
            db,
            test_user,
        )
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "FLAG_CLIENT_VERSION_UNSUPPORTED"
