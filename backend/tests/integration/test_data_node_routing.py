"""数据清除必须命中保存正文的节点；成功回包不能替代归属校验。"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.memory import Memory, MemoryStorageLocation, MemoryType
from app.models.tool_runtime import (
    ExecutionNode,
    ExecutionNodeStatus,
    ToolExecution,
    ToolExecutionStatus,
)
from app.models.user import User
from app.services.memory_node import LocalMemoryUnavailableError, drop_local_memory
from app.services.memory_service import delete_memory
from app.services.tool_runtime_service import (
    NodeJobOutcome,
    ToolRuntimeService,
    run_node_job,
    select_fresh_node,
)


@pytest.mark.asyncio
async def test_local_delete_uses_the_storing_node_not_the_latest_heartbeat(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真实数据库选节点，合成执行结果复现两台在线设备的误路由。"""
    now = datetime.now(UTC)
    nodes = [
        ExecutionNode(
            id=uuid.uuid4(),
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            name=f"node-{index}",
            platform="linux",
            app_version="0.1.0",
            capabilities=["memory.delete"],
            policy={"allowed_tools": ["memory.delete"]},
            status=ExecutionNodeStatus.online,
            last_seen_at=now - timedelta(seconds=5 if index == 0 else 0),
        )
        for index in range(2)
    ]
    db.add_all(nodes)
    await db.flush()
    memory = Memory(
        id=uuid.uuid4(),
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        node_id=nodes[0].id,
        memory_type=MemoryType.semantic,
        storage_location=MemoryStorageLocation.local_node,
        source_type="user_input",
    )
    db.add(memory)
    await db.commit()
    selected: list[uuid.UUID] = []
    create = ToolRuntimeService.create_execution

    async def complete(self, **kwargs):
        execution = await create(self, **kwargs)
        selected.append(execution.node_id)
        execution.status = ToolExecutionStatus.succeeded
        execution.result_json = {"data": {"deleted": True}}
        return execution

    monkeypatch.setattr(ToolRuntimeService, "create_execution", complete)
    await delete_memory(memory_id=memory.id, user_id=test_user.id, db=db)
    assert selected == [nodes[0].id]
    assert await db.get(Memory, memory.id) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["offline", "capability", "owner", "tenant", "missing"])
async def test_target_node_failure_never_falls_back_to_another_device(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    """指定设备不满足边界时不可借另一台在线设备返回成功。"""
    other = User(id=uuid.uuid4(), email="other@data.invalid", username="data-other")
    from app.services.governance.tenant_service import ensure_personal_tenant

    db.add(other)
    await ensure_personal_tenant(db, other)
    await db.flush()
    target = ExecutionNode(
        id=uuid.uuid4(),
        user_id=other.id if boundary == "owner" else test_user.id,
        tenant_id=other.tenant_id if boundary in {"tenant", "owner"} else test_user.tenant_id,
        name="target",
        platform="linux",
        app_version="0.1.0",
        capabilities=[] if boundary == "capability" else ["memory.delete"],
        policy={"allowed_tools": ["memory.delete"]},
        status=ExecutionNodeStatus.offline if boundary == "offline" else ExecutionNodeStatus.online,
        last_seen_at=datetime.now(UTC),
    )
    fallback = ExecutionNode(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="fallback",
        platform="linux",
        app_version="0.1.0",
        capabilities=["memory.delete"],
        policy={"allowed_tools": ["memory.delete"]},
        status=ExecutionNodeStatus.online,
        last_seen_at=datetime.now(UTC),
    )
    db.add_all([target, fallback])
    await db.commit()
    outcome = await run_node_job(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        node_id=uuid.uuid4() if boundary == "missing" else target.id,
        tool_name="memory.delete",
        arguments={"memoryId": "synthetic-memory"},
        db=db,
        timeout_seconds=1,
    )
    assert outcome.status == "unavailable"
    assert await db.scalar(select(ToolExecution.id)) is None
    assert (
        await select_fresh_node(user_id=test_user.id, tool_name="memory.delete", db=db)
    ).id == fallback.id


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [None, {}, {"deleted": False}, {"deleted": "true"}])
async def test_missing_delete_confirmation_preserves_the_memory(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch, payload
) -> None:
    """节点终态成功但没有明确的删除确认时仍视为未清除。"""
    memory = Memory(
        id=uuid.uuid4(),
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        node_id=uuid.uuid4(),
        memory_type=MemoryType.semantic,
        storage_location=MemoryStorageLocation.local_node,
        source_type="user_input",
    )

    async def malformed(**kwargs):
        return NodeJobOutcome(status="succeeded", data=payload)

    monkeypatch.setattr("app.services.memory_node.run_node_job", malformed)
    with pytest.raises(LocalMemoryUnavailableError, match="DELETE_UNCONFIRMED"):
        await drop_local_memory(memory=memory, db=db)
