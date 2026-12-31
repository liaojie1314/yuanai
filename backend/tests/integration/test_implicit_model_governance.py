"""自动标题不得把已被治理规则拒绝的模型作为隐式外发通道。"""

import uuid
from collections.abc import AsyncGenerator
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.feature_flag import FeatureFlag
from app.models.model_config import ModelConfig
from app.models.policy import PolicyVersion
from app.models.user import User
from app.services import ai_service, chat_service, conversation_title_service
from app.services.governance import model_registry_service
from tests.conftest import TestSessionLocal
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401


async def test_first_message_does_not_use_disabled_title_provider(
    client: AsyncClient,
    db: AsyncSession,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实 HTTP 创建首问，隐式标题调用也必须遵循模型禁用与地区闸。"""
    db.add(ModelConfig(model_key="agnes-2.5-flash", enabled=False))
    await db.commit()
    provider_call = AsyncMock(
        return_value=SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="stop", message=SimpleNamespace(content="synthetic title")
                )
            ]
        )
    )
    provider = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=provider_call))
    )
    monkeypatch.setattr(ai_service, "_get_client", lambda *_args: provider)
    monkeypatch.setattr(conversation_title_service, "AsyncSessionLocal", TestSessionLocal)

    async def synthetic_stream(*args: object, **kwargs: object) -> AsyncGenerator[tuple[str, str]]:
        yield ("content", "local synthetic answer")

    conversation = await client.post(
        "/api/v1/chat/conversations", json={"model": "runtime-test-model"}, headers=auth_headers
    )
    assert conversation.status_code == 201
    payload = {
        "conversation_id": conversation.json()["id"],
        "model": "agnes-2.5-flash",
        "message": {"content": "local title probe", "file_ids": []},
    }
    denied = await client.post("/api/v1/chat/stream", json=payload, headers=auth_headers)
    assert denied.status_code == 409
    assert denied.json()["detail"]["code"] == "MODEL_DISABLED"
    payload["model"] = "runtime-test-model"
    with patch("app.api.v1.chat.stream_chat", side_effect=synthetic_stream):
        allowed = await client.post("/api/v1/chat/stream", json=payload, headers=auth_headers)
    assert allowed.status_code == 200
    assert "local synthetic answer" in allowed.text
    assert provider_call.await_count == 0
    assert '"title_source": "fallback_final"' in allowed.text
    conversations = await client.get("/api/v1/chat/conversations", headers=auth_headers)
    current = next(
        item
        for item in conversations.json()["conversations"]
        if item["id"] == conversation.json()["id"]
    )
    assert current["titleSource"] == "fallback_final"


@pytest.mark.parametrize(
    ("state", "policy_scope"),
    [
        ("allowed", None),
        ("disabled", None),
        ("region", None),
        ("kill", None),
        ("circuit", None),
        ("fallback", None),
        ("policy", "platform"),
        ("policy", "tenant"),
        ("policy", "user"),
        ("policy", "assistant"),
    ],
)
async def test_local_title_model_obeys_governance_and_settles_title(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    state: str,
    policy_scope: str | None,
) -> None:
    """本地合成标题的允许/拒绝/合法改道均产生可结束的界面状态。"""
    title_model = "review-title-model"
    monkeypatch.setattr(ai_service, "CONVERSATION_TITLE_MODEL", title_model)
    monkeypatch.setattr(chat_service, "CONVERSATION_TITLE_MODEL", title_model)
    monkeypatch.setattr(
        model_registry_service,
        "AVAILABLE_MODELS",
        [*model_registry_service.AVAILABLE_MODELS, {"id": title_model, "context_length": 128000}],
    )
    monkeypatch.setitem(
        ai_service.PROVIDER_CONFIG,
        title_model,
        {"provider": "local-test", "base_url": "http://127.0.0.1:1"},
    )
    config = ModelConfig(model_key=title_model, data_region="local")
    if state in {"disabled", "fallback"}:
        config.enabled = False
    if state == "fallback":
        config.fallback_model_key = "runtime-test-large-model"
    if state == "region":
        config.data_region = None
    if state == "kill":
        db.add(FeatureFlag(key=f"model.{title_model}.disabled", enabled=True))
    if state == "circuit":
        config.circuit_state = "open"
    db.add(config)
    assistant_id: str | None = None
    if policy_scope is not None:
        bound = await client.post(
            "/api/v1/agent/assistants",
            json={"name": "Bound title policy", "default_model": "runtime-test-model"},
            headers=auth_headers,
        )
        assert bound.status_code == 201
        assistant_id = bound.json()["id"]
        primary = await db.get(ModelConfig, "runtime-test-model")
        assert primary is not None
        primary.data_region = "approved-fixture"
        policy = PolicyVersion(
            scope=policy_scope, version=1, rules={"allowed_data_regions": ["approved-fixture"]}
        )
        if policy_scope in {"tenant", "user", "assistant"}:
            policy.tenant_id = test_user.tenant_id
        if policy_scope in {"user", "assistant"}:
            policy.user_id = test_user.id
        if policy_scope == "assistant":
            policy.assistant_id = uuid.UUID(assistant_id)
        db.add(policy)
    await db.commit()
    if state == "fallback":
        resolved, _reason = await model_registry_service.resolve_model(db, title_model, test_user)
        assert resolved == "runtime-test-large-model"
    provider_call = AsyncMock(
        return_value=SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="stop", message=SimpleNamespace(content="synthetic title")
                )
            ]
        )
    )
    provider = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=provider_call))
    )
    monkeypatch.setattr(ai_service, "_get_client", lambda *_args: provider)
    monkeypatch.setattr(conversation_title_service, "AsyncSessionLocal", TestSessionLocal)

    async def synthetic_stream(*args: object, **kwargs: object) -> AsyncGenerator[tuple[str, str]]:
        yield ("content", "local synthetic answer")

    conversation_payload = {"model": "runtime-test-model"}
    if assistant_id is not None:
        conversation_payload["assistant_id"] = assistant_id
    conversation = await client.post(
        "/api/v1/chat/conversations", json=conversation_payload, headers=auth_headers
    )
    assert conversation.status_code == 201
    with patch("app.api.v1.chat.stream_chat", side_effect=synthetic_stream):
        response = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversation_id": conversation.json()["id"],
                "model": "runtime-test-model",
                "message": {"content": "local title probe", "file_ids": []},
            },
            headers=auth_headers,
        )
    assert response.status_code == 200
    assert "local synthetic answer" in response.text
    if state == "allowed":
        provider_call.assert_awaited_once()
        assert provider_call.await_args.kwargs["model"] == title_model
        assert '"title_source": "ai"' in response.text
    else:
        provider_call.assert_not_awaited()
        assert '"title_source": "fallback_final"' in response.text
