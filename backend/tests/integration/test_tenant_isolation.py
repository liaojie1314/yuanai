"""多租户隔离：核心表 tenant_id 写入接线与跨租户不可达。

两条覆盖路径（spec §4.3）：带 tenant_id 列的表直接按租户断言；
子表（messages / agent_steps 等）经父表外键派生租户边界，用跨租户构造行验证。
"""

from __future__ import annotations

import uuid

from fastapi import status
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token, hash_password
from app.models.conversation import Conversation
from app.models.file import File
from app.models.message import Message, MessageRole
from app.models.user import User
from app.services.governance.tenant_service import ensure_personal_tenant
from app.services.storage_service import storage
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401

# 创建链路必须把当前用户的租户写进行：任一创建点漏填都会撞 NOT NULL 或断言失败
TENANT_TABLES = (
    Conversation,
    File,
)


async def _make_user(db: AsyncSession, name: str) -> User:
    """建一个绑定 personal 租户的用户，返回带租户的持久化实例。"""

    suffix = uuid.uuid4().hex[:12]
    user = User(
        email=f"{name}-{suffix}@example.com",
        username=f"{name}{suffix}",
        hashed_password=hash_password("Test1234!"),
    )
    db.add(user)
    await ensure_personal_tenant(db, user)
    await db.commit()
    await db.refresh(user)
    return user


def _headers_for(user: User) -> dict[str, str]:
    """按用户签发访问令牌。"""

    token = create_access_token(str(user.id))
    return {"Authorization": f"Bearer {token}"}


class TestTenantIdFilledOnCreate:
    """创建路径把当前用户的 tenant_id 写进核心表。"""

    async def test_conversation_carries_owner_tenant(
        self, client: AsyncClient, test_user: User, db: AsyncSession
    ) -> None:
        """新建会话落库后 tenant_id 等于创建者租户。"""

        assert test_user.tenant_id is not None
        response = await client.post(
            "/api/v1/chat/conversations",
            json={"model": "deepseek-v4-flash"},
            headers=_headers_for(test_user),
        )
        assert response.status_code == status.HTTP_201_CREATED, response.text

        conv = await db.scalar(
            select(Conversation).where(
                Conversation.user_id == test_user.id,
            )
        )
        assert conv is not None
        assert conv.tenant_id == test_user.tenant_id

    async def test_agent_run_carries_owner_tenant(
        self, client: AsyncClient, test_user: User, db: AsyncSession
    ) -> None:
        """创建 Agent Run 落库后 tenant_id 等于创建者租户。"""

        assert test_user.tenant_id is not None
        assistants = await client.get("/api/v1/agent/assistants", headers=_headers_for(test_user))
        assert assistants.status_code == status.HTTP_200_OK, assistants.text
        assistant_id = assistants.json()[0]["id"]

        run_response = await client.post(
            "/api/v1/agent/runs",
            json={
                "assistant_id": assistant_id,
                "goal": "整理季度要点",
                "model": "runtime-test-model",
            },
            headers=_headers_for(test_user),
        )
        assert run_response.status_code == status.HTTP_202_ACCEPTED, run_response.text

        from app.models.agent_run import AgentRun

        run = await db.scalar(select(AgentRun).where(AgentRun.user_id == test_user.id))
        assert run is not None
        assert run.tenant_id == test_user.tenant_id

    async def test_memory_carries_owner_tenant(
        self, client: AsyncClient, test_user: User, db: AsyncSession
    ) -> None:
        """手动创建记忆落库后 tenant_id 等于创建者租户。"""

        assert test_user.tenant_id is not None
        assistants = await client.get("/api/v1/agent/assistants", headers=_headers_for(test_user))
        assistant_id = assistants.json()[0]["id"]

        response = await client.post(
            "/api/v1/memories",
            json={
                "assistantId": assistant_id,
                "memoryType": "profile",
                "content": "用户偏好简洁回复",
                "sourceType": "manual",
                "sourceId": "tenant-isolation-test",
                "sensitivity": "personal",
                "storageLocation": "cloud",
            },
            headers=_headers_for(test_user),
        )
        assert response.status_code == status.HTTP_201_CREATED, response.text

        from app.models.memory import Memory

        memory = await db.scalar(select(Memory).where(Memory.user_id == test_user.id))
        assert memory is not None
        assert memory.tenant_id == test_user.tenant_id

    async def test_uploaded_file_key_uses_tenant_prefix(
        self, client: AsyncClient, test_user: User, db: AsyncSession
    ) -> None:
        """新上传文件的存储 key 以 tenant/{namespace}/ 开头。"""

        assert test_user.tenant_id is not None
        from app.models.tenant import Tenant

        tenant = await db.get(Tenant, test_user.tenant_id)
        assert tenant is not None

        response = await client.post(
            "/api/v1/files/upload",
            files={"file": ("notes.txt", b"hello", "text/plain")},
            headers=_headers_for(test_user),
        )
        assert response.status_code == status.HTTP_201_CREATED, response.text

        file = await db.scalar(select(File).where(File.user_id == test_user.id))
        assert file is not None
        assert file.tenant_id == test_user.tenant_id
        assert file.s3_key.startswith(f"tenant/{tenant.namespace}/files/")
        # 新前缀对象能按原语义读取
        assert await storage.get_object(file.s3_key) == b"hello"


class TestCrossTenantIsolation:
    """直接写库构造跨租户行后，API 一律 404：直查表与父表派生子表都覆盖。"""

    async def _cross_tenant_fixture(self, db: AsyncSession) -> tuple[User, Conversation, Message]:
        """租户 B 的会话与其子消息；A 的请求对它们必须全部不可达。"""

        owner = await _make_user(db, "crossb")
        assert owner.tenant_id is not None
        conv = Conversation(
            user_id=owner.id,
            tenant_id=owner.tenant_id,
            model="deepseek-v4-flash",
        )
        db.add(conv)
        await db.flush()
        message = Message(
            conv_id=conv.id,
            role=MessageRole.user,
            content="租户 B 的私有消息",
        )
        db.add(message)
        await db.commit()
        return owner, conv, message

    async def test_conversation_of_other_tenant_unreachable(
        self, client: AsyncClient, test_user: User, db: AsyncSession
    ) -> None:
        """跨租户会话经消息列表端点不可达。

        会话端点的既有契约是 403 CONVERSATION_ACCESS_DENIED（见 test_chat.py），
        这里锁的是隔离本身：跨租户请求一律被拒，绝不返回对方的数据。
        """

        _owner, conv, _message = await self._cross_tenant_fixture(db)
        response = await client.get(
            f"/api/v1/chat/conversations/{conv.id}/messages",
            headers=_headers_for(test_user),
        )
        assert response.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND)

    async def test_agent_run_of_other_tenant_unreachable(
        self, client: AsyncClient, test_user: User, db: AsyncSession
    ) -> None:
        """跨租户 Run 的详情与派生 steps 端点都 404（子表经父 Run 派生）。"""

        from app.models.agent_run import AgentRun

        owner = await _make_user(db, "crossb2")
        assert owner.tenant_id is not None
        assistants = await client.get("/api/v1/agent/assistants", headers=_headers_for(owner))
        assistant_id = assistants.json()[0]["id"]
        run = AgentRun(
            user_id=owner.id,
            tenant_id=owner.tenant_id,
            assistant_id=uuid.UUID(assistant_id),
            goal="租户 B 的任务",
            model="deepseek-v4-flash",
        )
        db.add(run)
        await db.commit()

        detail = await client.get(f"/api/v1/agent/runs/{run.id}", headers=_headers_for(test_user))
        assert detail.status_code == status.HTTP_404_NOT_FOUND
        steps = await client.get(
            f"/api/v1/agent/runs/{run.id}/steps", headers=_headers_for(test_user)
        )
        assert steps.status_code == status.HTTP_404_NOT_FOUND

    async def test_memory_of_other_tenant_not_listed(
        self, client: AsyncClient, test_user: User, db: AsyncSession
    ) -> None:
        """跨租户记忆不出现在 A 的记忆列表里。"""

        from app.models.memory import Memory, MemoryStatus, MemoryType

        owner = await _make_user(db, "crossb3")
        assert owner.tenant_id is not None
        assistants = await client.get("/api/v1/agent/assistants", headers=_headers_for(owner))
        assistant_id = assistants.json()[0]["id"]
        db.add(
            Memory(
                user_id=owner.id,
                tenant_id=owner.tenant_id,
                assistant_id=uuid.UUID(assistant_id),
                memory_type=MemoryType.profile,
                content="租户 B 的记忆",
                source_type="manual",
                source_id="cross-tenant",
                status=MemoryStatus.active,
            )
        )
        await db.commit()

        listed = await client.get("/api/v1/memories", headers=_headers_for(test_user))
        assert listed.status_code == status.HTTP_200_OK
        items = listed.json()["items"]
        assert all(item["content"] != "租户 B 的记忆" for item in items)
