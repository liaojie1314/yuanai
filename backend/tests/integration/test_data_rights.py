"""数据权利的真实数据库、HTTP、磁盘与重启恢复集成验证。"""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.security import create_access_token
from app.models.agent_run import AgentModelCall, AgentRun, AgentRunStatus
from app.models.assistant import Assistant
from app.models.audit import AuditEvent
from app.models.automation import (
    Automation,
    AutomationStatus,
    AutomationTrigger,
    AutomationTriggerType,
)
from app.models.conversation import Conversation
from app.models.data_rights import DataJob
from app.models.file import File, MessageFile
from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeDocumentStatus,
    KnowledgeSource,
)
from app.models.memory import Memory, MemoryRelation, MemoryStorageLocation, MemoryType
from app.models.message import Message, MessageRole
from app.models.skill import Skill, SkillVersion, SkillVersionStatus
from app.models.tool_runtime import Artifact, ArtifactKind, ExecutionNode, ExecutionNodeStatus
from app.models.user import User
from app.services.governance import audit_service
from app.services.governance.tenant_service import ensure_personal_tenant
from app.services.storage_service import LocalStorageService
from app.tools.contracts import ToolRisk
from app.workers.data_rights_worker import run_data_rights_once
from tests.conftest import test_engine


@pytest.fixture
def isolated_storage(tmp_path, monkeypatch):
    """每项破坏性验证只触碰自己的合成临时目录。"""
    from app.core.config import settings

    monkeypatch.setattr(settings, "local_uploads_dir", str(tmp_path))
    storage = LocalStorageService()
    monkeypatch.setattr("app.services.governance.data_deletion.storage", storage)
    return storage


async def other_user(db):
    user = User(id=uuid.uuid4(), email="other-data@example.invalid", username="other-data")
    db.add(user)
    await ensure_personal_tenant(db, user)
    await db.commit()
    return user


async def seed_data(db, user, storage):
    """为七个数据域生成可识别的合成内容与独立账本。"""
    assistant = Assistant(
        user_id=user.id, tenant_id=user.tenant_id, name="data-assistant", default_model="local-test"
    )
    db.add(assistant)
    await db.flush()
    conv = Conversation(
        user_id=user.id, tenant_id=user.tenant_id, title="owned-conversation", model="local-test"
    )
    memory = Memory(
        user_id=user.id,
        tenant_id=user.tenant_id,
        memory_type=MemoryType.semantic,
        content="owned-memory",
        source_type="user_input",
    )
    base = KnowledgeBase(owner_id=user.id, tenant_id=user.tenant_id, name="owned-knowledge")
    skill = Skill(
        user_id=user.id,
        tenant_id=user.tenant_id,
        name="owned-skill",
        slug="owned-skill",
        description="owned-description",
    )
    automation = Automation(
        user_id=user.id,
        tenant_id=user.tenant_id,
        assistant_id=assistant.id,
        name="owned-automation",
        goal="owned-goal",
        timezone="UTC",
        status=AutomationStatus.paused,
    )
    db.add_all([conv, memory, base, skill, automation])
    await db.flush()
    message = Message(conv_id=conv.id, role=MessageRole.user, content="owned-message")
    source = KnowledgeSource(
        knowledge_base_id=base.id,
        tenant_id=user.tenant_id,
        name="owned-source",
        source_uri="https://example.invalid/?token=NEVER_EXPORT_SECRET",
    )
    run = AgentRun(
        user_id=user.id,
        tenant_id=user.tenant_id,
        assistant_id=assistant.id,
        conversation_id=conv.id,
        goal="NEVER_EXPORT_RUN_PROMPT",
        model="local-test",
        status=AgentRunStatus.succeeded,
        finished_at=datetime.now(UTC),
    )
    db.add_all([message, source, run])
    await db.flush()
    document = KnowledgeDocument(
        source_id=source.id,
        version=1,
        content_hash="a" * 64,
        normalized_content="NEVER_EXPORT_KNOWLEDGE_BODY",
        status=KnowledgeDocumentStatus.published,
    )
    file_key = f"files/{user.id}/{uuid.uuid4()}/attachment.txt"
    artifact_key = f"artifacts/{user.id}/{uuid.uuid4()}/result.txt"
    await storage.put_object(file_key, b"owned attachment", "text/plain")
    await storage.put_object(artifact_key, b"owned artifact", "text/plain")
    await storage.put_object(f"avatars/{user.id}/old.png", b"owned avatar", "image/png")
    file = File(
        user_id=user.id,
        tenant_id=user.tenant_id,
        filename="attachment.txt",
        mime_type="text/plain",
        size_bytes=16,
        s3_key=file_key,
    )
    artifact = Artifact(
        user_id=user.id,
        tenant_id=user.tenant_id,
        run_id=run.id,
        kind=ArtifactKind.document,
        name="result.txt",
        mime_type="text/plain",
        size_bytes=14,
        storage_key=artifact_key,
        sha256="b" * 64,
    )
    call = AgentModelCall(
        run_id=run.id,
        user_id=user.id,
        assistant_id=assistant.id,
        automation_id=automation.id,
        model_key="local-test",
        tokens=13,
        cost_cny=Decimal("0.123456789"),
        settled=True,
    )
    db.add_all([document, file, artifact, call])
    await db.flush()
    db.add_all(
        [
            MessageFile(message_id=message.id, file_id=file.id),
            KnowledgeChunk(
                document_id=document.id,
                chunk_index=0,
                content="owned-vector-content",
                char_start=0,
                char_end=20,
            ),
            MemoryRelation(
                memory_id=memory.id, subject="owned", predicate="is", object_value="synthetic"
            ),
            SkillVersion(
                skill_id=skill.id,
                version="1.0.0",
                manifest_text="name: owned-skill",
                skill_md="owned instructions",
                content_hash="c" * 64,
                required_tools=[],
                risk_ceiling=ToolRisk.read,
                status=SkillVersionStatus.draft,
            ),
            AutomationTrigger(
                automation_id=automation.id,
                trigger_type=AutomationTriggerType.once,
                scheduled_at=datetime.now(UTC) + timedelta(days=1),
            ),
        ]
    )
    await audit_service.record(
        db,
        action="data.synthetic_seed",
        actor=user,
        resource_type="user",
        resource_id=str(user.id),
        detail={"marker": "NEVER_EXPORT_AUDIT_DETAIL"},
    )
    await db.commit()
    return {
        "conversations": conv,
        "runs": run,
        "memories": memory,
        "knowledge": base,
        "skills": skill,
        "automations": automation,
        "artifact": artifact,
        "file": file,
        "ledger": call,
    }


async def finish_job(db, identifier):
    for _ in range(40):
        await run_data_rights_once(test_engine)
        db.expire_all()
        job = await db.get(DataJob, uuid.UUID(identifier))
        if job.status in {"completed", "failed"}:
            return job
        await db.rollback()
    raise AssertionError("worker did not complete the synthetic task")


@pytest.mark.asyncio
async def test_seven_category_export_is_durable_owned_and_expires(
    client, db, test_user, auth_headers, isolated_storage
):
    await seed_data(db, test_user, isolated_storage)
    other = await other_user(db)
    other_id = other.id
    await seed_data(db, other, isolated_storage)
    response = await client.post("/api/v1/me/data/export", headers=auth_headers)
    assert response.status_code == 202
    identifier = response.json()["id"]
    assert response.json()["status"] == "pending"
    assert (
        await client.get(f"/api/v1/me/data/export/{identifier}/download", headers=auth_headers)
    ).status_code == 409
    job = await finish_job(db, identifier)
    assert job.status == "completed", job.error
    assert job.progress == 100 and job.completed_items == 7
    payload = await client.get(
        f"/api/v1/me/data/export/{identifier}/download", headers=auth_headers
    )
    assert payload.status_code == 200
    assert payload.headers["cache-control"] == "no-store"
    data = payload.json()
    assert {
        "conversations",
        "runs",
        "memories",
        "knowledge",
        "skills",
        "automations",
        "audit",
    } <= data.keys()
    assert len(data["conversations"]["conversations"]) == 1
    assert data["conversations"]["messages"][0]["content"] == "owned-message"
    assert all(
        marker not in payload.text
        for marker in [
            "NEVER_EXPORT",
            "hashed_password",
            "mfa_secret_ref",
            "secret_ref",
            str(other_id),
        ]
    )
    other_headers = {"Authorization": f"Bearer {create_access_token(str(other_id))}"}
    for path in (f"/me/data/jobs/{identifier}", f"/me/data/export/{identifier}/download"):
        assert (await client.get(f"/api/v1{path}", headers=other_headers)).status_code == 404
    job.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    await run_data_rights_once(test_engine)
    await db.refresh(job)
    assert job.payload is None
    assert (
        await client.get(f"/api/v1/me/data/export/{identifier}/download", headers=auth_headers)
    ).status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scope", ["conversations", "runs", "memories", "knowledge", "skills", "automations"]
)
async def test_type_deletion_removes_data_and_derived_records_only_for_owner(
    scope, client, db, test_user, auth_headers, isolated_storage
):
    mine = await seed_data(db, test_user, isolated_storage)
    other = await other_user(db)
    theirs = await seed_data(db, other, isolated_storage)
    model, identifier, other_identifier = type(mine[scope]), mine[scope].id, theirs[scope].id
    ledger_id, ledger_amount = mine["ledger"].id, mine["ledger"].cost_cny
    file_key = mine["file"].s3_key
    response = await client.post(
        "/api/v1/me/data/delete", headers=auth_headers, json={"scope": scope, "confirmed": True}
    )
    assert response.status_code == 202
    job = await finish_job(db, response.json()["id"])
    assert job.status == "completed", job.error
    assert await db.get(model, identifier) is None
    assert await db.get(model, other_identifier) is not None
    ledger = await db.get(AgentModelCall, ledger_id)
    assert ledger.cost_cny == ledger_amount
    assert await audit_service.verify_chain(db)
    if scope == "memories":
        assert (
            await db.scalar(
                select(func.count())
                .select_from(MemoryRelation)
                .where(MemoryRelation.memory_id == identifier)
            )
            == 0
        )
    if scope == "knowledge":
        assert (
            await db.scalar(
                select(func.count())
                .select_from(KnowledgeSource)
                .where(KnowledgeSource.knowledge_base_id == identifier)
            )
            == 0
        )
    if scope == "conversations":
        with pytest.raises(FileNotFoundError):
            await isolated_storage.get_object(file_key)


@pytest.mark.asyncio
async def test_account_deletion_blocks_auth_removes_objects_and_preserves_receipt_and_ledger(
    client, db, test_user, auth_headers, isolated_storage
):
    mine = await seed_data(db, test_user, isolated_storage)
    owner_id, tenant_id = test_user.id, test_user.tenant_id
    ledger_id, amount = mine["ledger"].id, mine["ledger"].cost_cny
    file_key, artifact_key = mine["file"].s3_key, mine["artifact"].storage_key
    before_audit = list((await db.execute(select(AuditEvent.id, AuditEvent.hash))).all())
    other = await other_user(db)
    other_id = other.id
    await isolated_storage.put_object(f"avatars/{other_id}/keep.png", b"keep", "image/png")
    response = await client.post(
        "/api/v1/me/data/delete",
        headers=auth_headers,
        json={"scope": "all_account", "confirmed": True},
    )
    assert response.status_code == 202
    identifier, token = response.json()["id"], response.json()["receiptToken"]
    assert token and token not in str((await db.get(DataJob, uuid.UUID(identifier))).payload)
    assert (await client.get("/api/v1/auth/me", headers=auth_headers)).status_code in {401, 403}
    receipt_url = f"/api/v1/me/data/jobs/{identifier}/receipt"
    assert (await client.get(receipt_url, headers={"X-Data-Receipt": "x" * 32})).status_code == 404
    assert (await client.get(receipt_url, headers={"X-Data-Receipt": token})).status_code == 200
    job = await finish_job(db, identifier)
    assert job.status == "completed", job.error
    assert await db.get(User, owner_id) is None
    assert await db.get(User, other_id) is not None
    assert (await db.get(AgentModelCall, ledger_id)).cost_cny == amount
    for key in (file_key, artifact_key, f"avatars/{owner_id}/old.png"):
        with pytest.raises(FileNotFoundError):
            await isolated_storage.get_object(key)
    assert await isolated_storage.get_object(f"avatars/{other_id}/keep.png") == b"keep"
    for identifier_before, hash_before in before_audit:
        assert (await db.get(AuditEvent, identifier_before)).hash == hash_before
    assert await audit_service.verify_chain(db)
    receipt = await client.get(receipt_url, headers={"X-Data-Receipt": token})
    assert receipt.json()["status"] == "completed"
    assert receipt.json()["progress"] == 100
    assert "payload" not in receipt.json()
    assert (
        await db.scalar(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.tenant_id == tenant_id)
        )
        == 0
    )


@pytest.mark.asyncio
async def test_local_offline_failure_preserves_metadata_and_can_resume_after_restart(
    client, db, test_user, auth_headers, isolated_storage
):
    node = ExecutionNode(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="offline",
        platform="linux",
        app_version="0.1.0",
        capabilities=["memory.delete"],
        policy={"allowed_tools": ["memory.delete"]},
        status=ExecutionNodeStatus.offline,
    )
    db.add(node)
    await db.flush()
    memory = Memory(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        node_id=node.id,
        memory_type=MemoryType.semantic,
        source_type="user_input",
        storage_location=MemoryStorageLocation.local_node,
    )
    db.add(memory)
    await db.commit()
    memory_id, node_id = memory.id, node.id
    purge = await client.post(
        f"/api/v1/me/nodes/{node_id}/purge-local", json={"confirmed": True}, headers=auth_headers
    )
    assert purge.status_code == 409 and purge.json()["detail"]["code"] == "NODE_OFFLINE"
    response = await client.post(
        "/api/v1/me/data/delete",
        json={"scope": "memories", "confirmed": True},
        headers=auth_headers,
    )
    job = await finish_job(db, response.json()["id"])
    assert job.status == "failed" and job.error == "LOCAL_MEMORY_NODE_UNAVAILABLE"
    assert await db.get(Memory, memory_id) is not None
    assert job.completed_items == 0
    listed = await client.get("/api/v1/me/nodes", headers=auth_headers)
    assert listed.json()["nodes"][0]["localMemoryCount"] == 1
    assert listed.json()["nodes"][0]["localMemoryBytes"] is None


@pytest.mark.asyncio
async def test_running_job_resumes_without_losing_progress(
    client, db, test_user, auth_headers, isolated_storage
):
    await seed_data(db, test_user, isolated_storage)
    response = await client.post("/api/v1/me/data/export", headers=auth_headers)
    identifier = response.json()["id"]
    await run_data_rights_once(test_engine)
    db.expire_all()
    partial = await db.get(DataJob, uuid.UUID(identifier))
    assert partial.status == "running" and partial.completed_items == 1
    await db.rollback()
    completed = await finish_job(db, identifier)
    assert completed.status == "completed" and completed.completed_items == 7


@pytest.mark.asyncio
async def test_confirmation_and_busy_account_fail_before_any_deletion(
    client, db, test_user, auth_headers, isolated_storage
):
    mine = await seed_data(db, test_user, isolated_storage)
    assert (
        await client.post(
            "/api/v1/me/data/delete", json={"scope": "memories"}, headers=auth_headers
        )
    ).status_code == 422
    mine["runs"].status = AgentRunStatus.running
    await db.commit()
    response = await client.post(
        "/api/v1/me/data/delete",
        json={"scope": "all_account", "confirmed": True},
        headers=auth_headers,
    )
    assert (
        response.status_code == 409 and response.json()["detail"]["code"] == "DATA_WORK_IN_PROGRESS"
    )
    assert test_user.is_active
    assert await db.get(Memory, mine["memories"].id) is not None


@pytest.mark.asyncio
async def test_failed_account_cleanup_restores_login_and_retry_locks_it_again(
    client, db, test_user, auth_headers, isolated_storage
):
    owner_id = test_user.id
    memory = Memory(
        user_id=owner_id,
        tenant_id=test_user.tenant_id,
        memory_type=MemoryType.semantic,
        source_type="user_input",
        storage_location=MemoryStorageLocation.local_node,
    )
    db.add(memory)
    await db.commit()
    response = await client.post(
        "/api/v1/me/data/delete",
        json={"scope": "all_account", "confirmed": True},
        headers=auth_headers,
    )
    identifier = response.json()["id"]
    job = await finish_job(db, identifier)
    assert job.status == "failed"
    assert (await db.get(User, owner_id)).is_active
    assert (await client.get("/api/v1/auth/me", headers=auth_headers)).status_code == 200
    retry = await client.post(f"/api/v1/me/data/jobs/{identifier}/retry", headers=auth_headers)
    assert retry.status_code == 200 and retry.json()["status"] == "pending"
    assert not (await db.get(User, owner_id)).is_active


@pytest.mark.asyncio
async def test_local_export_explains_missing_bodies_and_deletion_invalidates_old_exports(
    client, db, test_user, auth_headers, isolated_storage
):
    db.add(
        Memory(
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            memory_type=MemoryType.semantic,
            source_type="user_input",
            storage_location=MemoryStorageLocation.local_node,
        )
    )
    await db.commit()
    exported = await client.post("/api/v1/me/data/export", headers=auth_headers)
    identifier = exported.json()["id"]
    await finish_job(db, identifier)
    payload = (
        await client.get(f"/api/v1/me/data/export/{identifier}/download", headers=auth_headers)
    ).json()
    assert payload["memories"]["items"][0]["content"] is None
    assert payload["memories"]["local_bodies_included"] is False
    deletion = await client.post(
        "/api/v1/me/data/delete",
        json={"scope": "memories", "confirmed": True},
        headers=auth_headers,
    )
    assert deletion.status_code == 202
    assert (
        await client.get(f"/api/v1/me/data/export/{identifier}/download", headers=auth_headers)
    ).status_code == 409
