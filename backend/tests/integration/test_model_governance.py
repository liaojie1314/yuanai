"""模型控制面：启停/熔断/灰度/fallback/价格版本化/requested_model。"""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun
from app.models.assistant import Assistant
from app.models.model_config import ModelConfig, ModelPrice
from app.models.user import User
from app.services.governance import model_registry_service
from app.services.governance.model_registry_service import ModelGovernanceError


async def test_no_config_rows_matches_code_catalog(
    client: AsyncClient, db: AsyncSession, auth_headers: dict[str, str]
) -> None:
    """无治理配置时目录与代码目录一致（半迁移兼容存量）。"""

    resp = await client.get("/api/v1/models", headers=auth_headers)
    assert resp.status_code == 200
    ids = {m["id"] for m in resp.json()["models"]}
    assert "agnes-3.0-flash" in ids
    assert "deepseek-v4-flash" in ids


async def test_disabled_model_excluded_and_rejected(
    client: AsyncClient, db: AsyncSession, test_user: User, auth_headers: dict[str, str]
) -> None:
    db.add(ModelConfig(model_key="deepseek-v4-flash", enabled=False, updated_by="test"))
    await db.commit()

    resp = await client.get("/api/v1/models", headers=auth_headers)
    assert "deepseek-v4-flash" not in {m["id"] for m in resp.json()["models"]}

    with pytest.raises(ModelGovernanceError) as info:
        await model_registry_service.check_model_available(db, "deepseek-v4-flash", test_user)
    assert info.value.code == "MODEL_DISABLED"


async def test_open_circuit_rejects_new_use(db: AsyncSession, test_user: User) -> None:
    await model_registry_service.open_circuit(db, "deepseek-v4-pro", "演练", "tester")
    await db.commit()

    with pytest.raises(ModelGovernanceError) as info:
        await model_registry_service.check_model_available(db, "deepseek-v4-pro", test_user)
    assert info.value.code == "MODEL_CIRCUIT_OPEN"

    await model_registry_service.close_circuit(db, "deepseek-v4-pro", "tester")
    await db.commit()
    await model_registry_service.check_model_available(db, "deepseek-v4-pro", test_user)


async def test_gray_tenant_allowlist_excludes_others(db: AsyncSession, test_user: User) -> None:
    other_tenant = "00000000-0000-0000-0000-000000000001"
    db.add(ModelConfig(model_key="deepseek-v4-flash", gray_tenant_ids=[other_tenant]))
    await db.commit()

    with pytest.raises(ModelGovernanceError) as info:
        await model_registry_service.check_model_available(db, "deepseek-v4-flash", test_user)
    assert info.value.code == "MODEL_GRAY_EXCLUDED"


async def test_fallback_used_when_compatible_and_recorded(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """source-test-model 关停并 fallback 到同能力的 fallback-test-model。"""

    monkeypatch.setattr(
        model_registry_service,
        "AVAILABLE_MODELS",
        [
            {"id": "source-test-model", "context_length": 128000},
            {"id": "fallback-test-model", "context_length": 128000},
        ],
    )
    db.add(
        ModelConfig(
            model_key="source-test-model",
            enabled=False,
            fallback_model_key="fallback-test-model",
        )
    )
    await db.commit()

    db.add(ModelConfig(model_key="fallback-test-model", data_region="local"))
    await db.commit()
    actual, reason = await model_registry_service.resolve_model(db, "source-test-model", test_user)
    assert actual == "fallback-test-model"
    assert reason is not None and "MODEL_DISABLED" in reason

    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="fallback 助理",
        default_model="source-test-model",
    )
    db.add(assistant)
    await db.commit()
    await db.refresh(assistant)
    resp = await client.post(
        "/api/v1/agent/runs",
        headers=auth_headers,
        json={"assistantId": str(assistant.id), "goal": "fallback 记录", "idempotencyKey": "fb-1"},
    )
    assert resp.status_code == 202, resp.text
    run = await db.get(AgentRun, resp.json()["id"])
    assert run is not None
    assert run.requested_model == "source-test-model"
    assert run.model == "fallback-test-model"


async def test_incompatible_fallback_rejected(db: AsyncSession, test_user: User) -> None:
    """vision 模型关停，fallback 指向非 vision 模型 → 拒绝而不是降级。"""

    db.add(
        ModelConfig(
            model_key="agnes-3.0-flash",
            enabled=False,
            fallback_model_key="deepseek-v4-flash",
        )
    )
    await db.commit()
    with pytest.raises(ModelGovernanceError) as info:
        await model_registry_service.resolve_model(db, "agnes-3.0-flash", test_user)
    assert info.value.code == "MODEL_DISABLED"


async def test_price_for_is_versioned(db: AsyncSession) -> None:
    now = datetime.now(UTC)
    old_at = now - timedelta(days=10)
    db.add(
        ModelPrice(
            model_key="agnes-3.0-flash",
            prices={"input": 1.0, "output": 2.0},
            effective_from=old_at,
        )
    )
    db.add(
        ModelPrice(
            model_key="agnes-3.0-flash",
            prices={"input": 1.5, "output": 3.0},
            effective_from=now,
        )
    )
    await db.commit()

    current = await model_registry_service.price_for(db, "agnes-3.0-flash")
    assert current is not None and current["input"] == 1.5
    historical = await model_registry_service.price_for(
        db, "agnes-3.0-flash", at=now - timedelta(days=5)
    )
    assert historical is not None and historical["input"] == 1.0
    missing = await model_registry_service.price_for(db, "agnes-2.5-flash")
    assert missing is None
