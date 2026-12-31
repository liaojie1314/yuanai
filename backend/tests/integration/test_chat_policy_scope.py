"""聊天模型解析必须消费平台、租户、用户与已绑定助理的有效策略。"""

import uuid
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.policy import PolicyVersion
from app.models.user import User
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401


@pytest.mark.parametrize(
    ("scope", "temporary"),
    [
        ("platform", False),
        ("platform", True),
        ("tenant", False),
        ("tenant", True),
        ("user", False),
        ("user", True),
        ("assistant", False),
    ],
)
async def test_chat_uses_effective_region_policy(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    auth_headers: dict[str, str],
    scope: str,
    temporary: bool,
) -> None:
    """地区交集为空时，聊天须与 Agent Run 一样在模型调用前拒绝。"""
    assistants = await client.get("/api/v1/agent/assistants", headers=auth_headers)
    assert assistants.status_code == 200
    assistant_id = assistants.json()[0]["id"]
    if scope == "assistant":
        bound = await client.post(
            "/api/v1/agent/assistants",
            json={"name": "Bound policy", "default_model": "runtime-test-model"},
            headers=auth_headers,
        )
        assert bound.status_code == 201
        assert bound.json()["id"] != assistant_id
        assistant_id = bound.json()["id"]
    policy = PolicyVersion(scope=scope, version=1, rules={"allowed_data_regions": []})
    if scope in {"tenant", "user", "assistant"}:
        policy.tenant_id = test_user.tenant_id
    if scope in {"user", "assistant"}:
        policy.user_id = test_user.id
    if scope == "assistant":
        policy.assistant_id = uuid.UUID(assistant_id)
    db.add(policy)
    await db.commit()

    run = await client.post(
        "/api/v1/agent/runs",
        json={
            "assistant_id": assistant_id,
            "goal": "local policy probe",
            "model": "runtime-test-model",
        },
        headers=auth_headers,
    )
    assert run.status_code == 409
    assert run.json()["detail"]["code"] == "MODEL_REGION_DENIED"

    model_calls: list[str] = []

    async def synthetic_stream(*args: object, **kwargs: object) -> AsyncGenerator[tuple[str, str]]:
        model_calls.append("called")
        yield ("content", "local synthetic output")

    if temporary:
        endpoint = "/api/v1/chat/stream/temporary"
        payload = {
            "model": "runtime-test-model",
            "messages": [{"role": "user", "content": "local probe"}],
        }
    else:
        conversation = await client.post(
            "/api/v1/chat/conversations",
            json={"model": "runtime-test-model", "assistant_id": assistant_id},
            headers=auth_headers,
        )
        assert conversation.status_code == 201
        endpoint = "/api/v1/chat/stream"
        payload = {
            "model": "runtime-test-model",
            "conversation_id": conversation.json()["id"],
            "message": {"content": "local probe", "file_ids": []},
        }
    with (
        patch("app.api.v1.chat.stream_chat", side_effect=synthetic_stream),
        patch("app.api.v1.chat.generate_and_store_title", new=AsyncMock(return_value=None)),
    ):
        response = await client.post(endpoint, json=payload, headers=auth_headers)
    assert response.status_code == 409, (scope, temporary, model_calls)
    assert response.json()["detail"]["code"] == "MODEL_REGION_DENIED"
    assert model_calls == []
