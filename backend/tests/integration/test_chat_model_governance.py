"""聊天两条 HTTP 路径必须消费同一模型治理闸。"""

from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.feature_flag import FeatureFlag
from app.models.model_config import ModelConfig
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401


@pytest.mark.parametrize("temporary", [False, True], ids=["saved-chat", "temporary-chat"])
@pytest.mark.parametrize(
    ("restriction", "error_code"),
    [
        ("disabled", "MODEL_DISABLED"),
        ("circuit", "MODEL_CIRCUIT_OPEN"),
        ("kill", "MODEL_DISABLED"),
        ("region", "MODEL_REGION_DENIED"),
    ],
)
async def test_chat_rejects_model_before_provider_call(
    client: AsyncClient,
    db: AsyncSession,
    auth_headers: dict[str, str],
    temporary: bool,
    restriction: str,
    error_code: str,
) -> None:
    """只替代模型输出，真实身份、数据库配置和 HTTP 治理消费者保持运行。"""
    model = "runtime-test-model"
    config = await db.get(ModelConfig, model)
    assert config is not None
    if restriction == "disabled":
        config.enabled = False
    elif restriction == "circuit":
        config.circuit_state = "open"
    elif restriction == "kill":
        db.add(FeatureFlag(key=f"model.{model}.disabled", enabled=True))
    else:
        config.data_region = None
    await db.commit()

    model_calls: list[str] = []

    async def synthetic_stream(*args: object, **kwargs: object) -> AsyncGenerator[tuple[str, str]]:
        model_calls.append("called")
        yield ("content", "local synthetic output")

    if temporary:
        endpoint = "/api/v1/chat/stream/temporary"
        payload = {"model": model, "messages": [{"role": "user", "content": "local probe"}]}
    else:
        conversation = await client.post(
            "/api/v1/chat/conversations", json={"model": model}, headers=auth_headers
        )
        assert conversation.status_code == 201
        endpoint = "/api/v1/chat/stream"
        payload = {
            "model": model,
            "conversation_id": conversation.json()["id"],
            "message": {"content": "local probe", "file_ids": []},
        }

    with (
        patch("app.api.v1.chat.stream_chat", side_effect=synthetic_stream),
        patch("app.api.v1.chat.generate_and_store_title", new=AsyncMock(return_value=None)),
    ):
        response = await client.post(endpoint, json=payload, headers=auth_headers)

    assert response.status_code == 409, (restriction, temporary, model_calls)
    assert response.json()["detail"]["code"] == error_code
    assert model_calls == []


@pytest.mark.parametrize("temporary", [False, True], ids=["saved-chat", "temporary-chat"])
@pytest.mark.parametrize("fallback", [False, True], ids=["requested-model", "allowed-fallback"])
async def test_chat_calls_resolved_allowed_model(
    client: AsyncClient,
    db: AsyncSession,
    auth_headers: dict[str, str],
    temporary: bool,
    fallback: bool,
) -> None:
    """合法模型仍可开流，合法 fallback 必须传入真实解析得到的模型标识。"""
    model = "runtime-test-model"
    expected_model = "runtime-test-large-model" if fallback else model
    if fallback:
        config = await db.get(ModelConfig, model)
        assert config is not None
        config.enabled = False
        config.fallback_model_key = expected_model
        await db.commit()

    model_calls: list[object] = []

    async def synthetic_stream(*args: object, **kwargs: object) -> AsyncGenerator[tuple[str, str]]:
        model_calls.append(args[0])
        yield ("content", "local synthetic output")

    if temporary:
        endpoint = "/api/v1/chat/stream/temporary"
        payload = {"model": model, "messages": [{"role": "user", "content": "local probe"}]}
    else:
        conversation = await client.post(
            "/api/v1/chat/conversations", json={"model": model}, headers=auth_headers
        )
        assert conversation.status_code == 201
        endpoint = "/api/v1/chat/stream"
        payload = {
            "model": model,
            "conversation_id": conversation.json()["id"],
            "message": {"content": "local probe", "file_ids": []},
        }

    with (
        patch("app.api.v1.chat.stream_chat", side_effect=synthetic_stream),
        patch("app.api.v1.chat.generate_and_store_title", new=AsyncMock(return_value=None)),
    ):
        response = await client.post(endpoint, json=payload, headers=auth_headers)

    assert response.status_code == 200
    assert "local synthetic output" in response.text
    assert model_calls == [expected_model]
