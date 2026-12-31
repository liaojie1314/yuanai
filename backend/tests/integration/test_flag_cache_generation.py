"""通用flag的旧查询结果不能在新版本下回填缓存。"""

import asyncio

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.governance import flag_service
from tests.conftest import TestSessionLocal
from tests.unit.test_flag_service import _FakeRedis


async def test_old_query_does_not_poison_new_generation_cache(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两个独立会话控制读写交错，下一消费者必须看到提交后的新值。"""
    monkeypatch.setattr(flag_service, "redis_client", _FakeRedis())
    flag_service.reset_cache()
    await flag_service.upsert_flag(db, "feature.generation", enabled=False)
    await db.commit()
    read_old = asyncio.Event()
    resume = asyncio.Event()
    async with TestSessionLocal() as reader:
        original = reader.scalar
        first = True

        async def delayed(*args, **kwargs):
            nonlocal first
            value = await original(*args, **kwargs)
            if first:
                first = False
                read_old.set()
                await resume.wait()
            return value

        monkeypatch.setattr(reader, "scalar", delayed)
        task = asyncio.create_task(flag_service.enabled(reader, "feature.generation"))
        await read_old.wait()
        await flag_service.upsert_flag(db, "feature.generation", enabled=True)
        await db.commit()
        resume.set()
        assert await task is False
        assert await flag_service.enabled(reader, "feature.generation") is True
