"""重启后的本机删除认领，以及失败清除不阻挡下一次注销。"""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from app.models.data_rights import DataJob
from app.models.memory import Memory, MemoryStorageLocation, MemoryType
from app.models.tool_runtime import (
    ExecutionNode,
    ExecutionNodeStatus,
    ToolExecution,
    ToolExecutionStatus,
)
from app.models.user import User
from app.services.tool_runtime_service import ToolRuntimeService
from app.workers.data_rights_worker import run_data_rights_once
from tests.conftest import TestSessionLocal, test_engine


async def local_memory(db, user):
    node = ExecutionNode(
        user_id=user.id,
        tenant_id=user.tenant_id,
        name="restart-node",
        platform="linux",
        app_version="0.2.0",
        status=ExecutionNodeStatus.online,
        last_seen_at=datetime.now(UTC),
        capabilities=["memory.delete"],
        policy={"allowed_tools": ["memory.delete"]},
    )
    db.add(node)
    await db.flush()
    memory = Memory(
        user_id=user.id,
        tenant_id=user.tenant_id,
        node_id=node.id,
        memory_type=MemoryType.semantic,
        source_type="synthetic",
        storage_location=MemoryStorageLocation.local_node,
    )
    db.add(memory)
    await db.commit()
    return node, memory


@pytest.mark.asyncio
async def test_worker_reattaches_to_the_same_durable_node_delete(
    client, db, test_user, auth_headers, monkeypatch
):
    node, memory = await local_memory(db, test_user)
    memory_id = memory.id
    requested = await client.post(
        "/api/v1/me/data/delete",
        json={"scope": "memories", "confirmed": True},
        headers=auth_headers,
    )
    job_id = uuid.UUID(requested.json()["id"])
    job = await db.get(DataJob, job_id)
    job.status = "running"
    execution = await ToolRuntimeService().create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        node_id=node.id,
        tool_name="memory.delete",
        arguments={"memoryId": str(memory_id)},
        execution_location="desktop",
        db=db,
    )
    execution_id = execution.id
    await db.commit()

    async def no_duplicate(*args, **kwargs):
        raise AssertionError("restart must reuse the pending execution")

    async def synthetic_result():
        await asyncio.sleep(0.1)
        async with TestSessionLocal() as terminal:
            pending = await terminal.get(ToolExecution, execution_id)
            pending.status = ToolExecutionStatus.succeeded
            pending.result_json = {"data": {"deleted": True}}
            await terminal.commit()

    monkeypatch.setattr(ToolRuntimeService, "create_execution", no_duplicate)
    await asyncio.gather(run_data_rights_once(test_engine), synthetic_result())
    await run_data_rights_once(test_engine)
    db.expire_all()
    assert (await db.get(DataJob, job_id)).status == "completed"
    assert await db.get(Memory, memory_id) is None
    assert await db.scalar(select(func.count()).select_from(ToolExecution)) == 1


@pytest.mark.asyncio
async def test_offline_interrupted_delete_preserves_index_and_allows_account_retry(
    client, db, test_user, auth_headers
):
    node, memory = await local_memory(db, test_user)
    owner_id, memory_id = test_user.id, memory.id
    requested = await client.post(
        "/api/v1/me/data/delete",
        json={"scope": "all_account", "confirmed": True},
        headers=auth_headers,
    )
    assert requested.status_code == 202
    job_id = uuid.UUID(requested.json()["id"])
    execution = await ToolRuntimeService().create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        node_id=node.id,
        tool_name="memory.delete",
        arguments={"memoryId": str(memory_id)},
        execution_location="desktop",
        db=db,
    )
    execution_id = execution.id
    node.status = ExecutionNodeStatus.offline
    await db.commit()
    await run_data_rights_once(test_engine)
    db.expire_all()
    job = await db.get(DataJob, job_id)
    assert job.status == "failed" and job.error == "LOCAL_MEMORY_NODE_UNAVAILABLE"
    assert await db.get(Memory, memory_id) is not None
    pending = await db.get(ToolExecution, execution_id)
    assert (
        pending.status == ToolExecutionStatus.failed
        and pending.error_code == "DATA_DELETE_INTERRUPTED"
    )
    assert (await db.get(User, owner_id)).is_active
    retry = await client.post(f"/api/v1/me/data/jobs/{job_id}/retry", headers=auth_headers)
    assert retry.status_code == 200 and retry.json()["receiptToken"]
