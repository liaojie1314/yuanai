"""记忆归属节点与助理记忆类型开关的持久化单元测试。"""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Assistant,
    Memory,
    MemoryStorageLocation,
    MemoryType,
    User,
)
from app.models.tool_runtime import ExecutionNode


async def _assistant(db: AsyncSession, user: User) -> Assistant:
    """创建一个可供记忆挂靠的默认助理；租户取自用户行。"""

    assistant = Assistant(
        user_id=user.id,
        tenant_id=user.tenant_id,
        name="默认",
        default_model="agnes-2.5-flash",
        is_default=True,
    )
    db.add(assistant)
    await db.flush()
    return assistant


async def _node(db: AsyncSession, user_id: uuid.UUID, tenant_id: uuid.UUID) -> ExecutionNode:
    """创建一个桌面执行节点，满足 memories.node_id 的外键约束。"""

    node = ExecutionNode(
        user_id=user_id,
        tenant_id=tenant_id,
        name="测试节点",
        platform="linux",
        app_version="0.0.1",
        capabilities=[],
    )
    db.add(node)
    await db.flush()
    return node


@pytest.mark.asyncio
async def test_local_node_memory_persists_without_cloud_content(db, test_user: User) -> None:
    """local_node 记忆在云端只留元数据，content 为空并记录归属节点。"""

    assistant = await _assistant(db, test_user)
    node_id = (await _node(db, test_user.id, test_user.tenant_id)).id
    memory = Memory(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        assistant_id=assistant.id,
        memory_type=MemoryType.profile,
        content=None,
        source_type="user_input",
        storage_location=MemoryStorageLocation.local_node,
        node_id=node_id,
    )
    db.add(memory)
    await db.flush()
    assert memory.content is None
    assert memory.node_id == node_id


@pytest.mark.asyncio
async def test_assistant_can_disable_a_memory_type(db, test_user: User) -> None:
    """助理上的记忆类型开关可持久化，供自动激活策略读取。"""

    assistant = await _assistant(db, test_user)
    assistant_id = assistant.id
    assistant.disabled_memory_types = [MemoryType.episodic.value]
    await db.flush()
    db.expire(assistant)
    stored = await db.scalar(select(Assistant).where(Assistant.id == assistant_id))
    assert stored is not None
    assert stored.disabled_memory_types == ["episodic"]


@pytest.mark.asyncio
async def test_create_candidate_rejects_a_memory_without_a_source(db, test_user: User) -> None:
    """来源 id 缺失的候选不得落库：没有来源的记忆永远引用不回原文。"""

    from app.schemas.memory import MemoryCreateCandidate
    from app.services.memory_service import MemoryPolicyError, create_candidate

    assistant = await _assistant(db, test_user)
    for source_id in (None, "   "):
        request = MemoryCreateCandidate(
            assistant_id=assistant.id,
            memory_type=MemoryType.preference,
            content="记忆内容A",
            source_type="user_input",
            source_id=source_id,
        )
        with pytest.raises(MemoryPolicyError):
            await create_candidate(
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                request=request,
                db=db,
            )
    assert (await db.scalars(select(Memory).where(Memory.user_id == test_user.id))).all() == []
