"""保留期限必须由周期消费者清除真实内容，且不能改变计费与审计。"""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.agent_run import (
    AgentModelCall,
    AgentRun,
    AgentRunStatus,
    AgentStep,
    AgentStepKind,
    AgentStepStatus,
)
from app.models.assistant import Assistant
from app.models.conversation import Conversation
from app.models.data_rights import DataRetention
from app.models.message import Message, MessageRole
from app.models.tool_runtime import Artifact, ArtifactKind, ToolExecution, ToolExecutionStatus
from app.services.governance import audit_service
from app.services.governance.retention_service import sweep_retentions
from tests.integration.test_data_rights import isolated_storage as isolated_storage
from tests.integration.test_data_rights import other_user


@pytest.mark.asyncio
async def test_retention_changes_clear_null_and_reject_invalid_days(
    client, db, test_user, auth_headers
):
    response = await client.put(
        "/api/v1/me/retention",
        headers=auth_headers,
        json={"conversationsDays": 10, "screenshotDays": 1, "toolLogDays": 5, "artifactDays": 7},
    )
    assert response.status_code == 200
    assert response.json()["conversationsDays"] == 10
    assert response.json()["lastSweptAt"] is None
    response = await client.put(
        "/api/v1/me/retention", headers=auth_headers, json={"artifactDays": None}
    )
    assert response.json()["artifactDays"] is None
    assert response.json()["conversationsDays"] == 10
    for invalid in (0, -1, 3651, True, "1"):
        assert (
            await client.put(
                "/api/v1/me/retention", headers=auth_headers, json={"toolLogDays": invalid}
            )
        ).status_code == 422
    assert await audit_service.verify_chain(db)


@pytest.mark.asyncio
async def test_periodic_consumer_deletes_expired_owned_objects_and_scrubs_tool_logs(
    db, test_user, isolated_storage
):
    now = datetime.now(UTC)
    old = now - timedelta(days=20)
    other = await other_user(db)
    old_conv = Conversation(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        title="expired",
        model="local",
        created_at=old,
        updated_at=old,
    )
    fresh_conv = Conversation(
        user_id=test_user.id, tenant_id=test_user.tenant_id, title="recent", model="local"
    )
    other_conv = Conversation(
        user_id=other.id,
        tenant_id=other.tenant_id,
        title="other-old",
        model="local",
        created_at=old,
        updated_at=old,
    )
    assistant = Assistant(
        user_id=test_user.id, tenant_id=test_user.tenant_id, name="retention", default_model="local"
    )
    db.add_all([old_conv, fresh_conv, other_conv, assistant])
    await db.flush()
    run = AgentRun(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        assistant_id=assistant.id,
        conversation_id=fresh_conv.id,
        goal="owned goal",
        model="local",
        status=AgentRunStatus.succeeded,
        created_at=old,
        finished_at=old,
    )
    db.add(run)
    await db.flush()
    step = AgentStep(
        run_id=run.id,
        sequence=1,
        kind=AgentStepKind.tool,
        status=AgentStepStatus.succeeded,
        input_json={"secret_log": "old input"},
        output_json={"body": "old output"},
        finished_at=old,
    )
    tool = ToolExecution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        run_id=run.id,
        tool_name="browser_screenshot",
        tool_version="1.0.0",
        execution_location="cloud",
        risk_level="read",
        arguments_hash="h" * 64,
        arguments_preview={"url": "old source"},
        arguments_encrypted="old encrypted input",
        result_json={"data": {"body": "old output"}},
        result_summary="old summary",
        error_message="old detail",
        status=ToolExecutionStatus.succeeded,
        created_at=old,
        finished_at=old,
    )
    message = Message(
        conv_id=fresh_conv.id,
        role=MessageRole.assistant,
        content="keep message",
        tool_calls=[{"name": "browser_screenshot", "output": "old output"}],
        created_at=old,
    )
    ledger = AgentModelCall(
        run_id=run.id,
        user_id=test_user.id,
        model_key="local",
        tokens=10,
        cost_cny=Decimal("0.09"),
        settled=True,
    )
    db.add_all([step, tool, message, ledger])
    await db.flush()
    artifacts = []
    for name, user, created, expiry, execution in [
        ("screenshot", test_user, old, None, tool.id),
        ("artifact", test_user, old, None, None),
        ("fresh", test_user, now, None, None),
        ("other", other, old, None, None),
        ("explicit-expiry", test_user, now, old, None),
    ]:
        key = f"artifacts/{user.id}/{uuid.uuid4()}/{name}.png"
        await isolated_storage.put_object(key, name.encode(), "image/png")
        artifact = Artifact(
            user_id=user.id,
            tenant_id=user.tenant_id,
            name=name,
            mime_type="image/png",
            kind=ArtifactKind.image,
            storage_key=key,
            size_bytes=len(name),
            sha256="d" * 64,
            tool_execution_id=execution,
            created_at=created,
            expires_at=expiry,
        )
        db.add(artifact)
        artifacts.append(artifact)
    policy = DataRetention(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        conversations_days=10,
        screenshot_days=2,
        tool_log_days=5,
        artifact_days=10,
    )
    db.add(policy)
    await audit_service.record(
        db, action="retention.synthetic", actor=test_user, detail={"count": 1}
    )
    await db.commit()
    old_id, fresh_id, other_id = old_conv.id, fresh_conv.id, other_conv.id
    await sweep_retentions(db, now=now)
    await db.refresh(tool)
    await db.refresh(step)
    await db.refresh(message)
    assert await db.get(Conversation, old_id) is None
    assert await db.get(Conversation, fresh_id) is not None
    assert await db.get(Conversation, other_id) is not None
    for artifact in artifacts:
        if artifact.name in {"fresh", "other"}:
            assert await isolated_storage.get_object(artifact.storage_key) == artifact.name.encode()
        else:
            assert await db.scalar(select(Artifact.id).where(Artifact.id == artifact.id)) is None
            with pytest.raises(FileNotFoundError):
                await isolated_storage.get_object(artifact.storage_key)
    assert tool.arguments_preview == {} and tool.arguments_encrypted is None
    assert tool.result_json is None and tool.error_message is None
    assert tool.arguments_hash == "h" * 64 and tool.status == ToolExecutionStatus.succeeded
    assert step.input_json is None and step.output_json is None
    assert message.tool_calls is None and message.content == "keep message"
    assert (await db.get(AgentModelCall, ledger.id)).cost_cny == Decimal("0.09")
    assert policy.last_swept_at == now and policy.last_error is None
    assert await audit_service.verify_chain(db)


@pytest.mark.asyncio
async def test_failed_storage_purge_keeps_artifact_and_reports_failure(
    db, test_user, isolated_storage, monkeypatch
):
    now = datetime.now(UTC)
    artifact = Artifact(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="blocked",
        mime_type="text/plain",
        kind=ArtifactKind.document,
        storage_key=f"artifacts/{test_user.id}/blocked.txt",
        size_bytes=4,
        sha256="e" * 64,
        created_at=now - timedelta(days=10),
    )
    policy = DataRetention(user_id=test_user.id, tenant_id=test_user.tenant_id, artifact_days=1)
    db.add_all([artifact, policy])
    await isolated_storage.put_object(artifact.storage_key, b"keep", "text/plain")
    await db.commit()

    async def denied(key):
        raise PermissionError("must not be exposed")

    monkeypatch.setattr(isolated_storage, "purge_object", denied)
    await sweep_retentions(db, now=now)
    assert await db.get(Artifact, artifact.id) is not None
    assert policy.last_error == "DATA_STORAGE_UNAVAILABLE"
    assert await isolated_storage.get_object(artifact.storage_key) == b"keep"
