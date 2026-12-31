"""Worker 心跳：周期写 Redis 键，供队列健康页观测消费活性。"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime

from app.core.redis import redis_client

BEAT_INTERVAL_SECONDS = 15.0


async def beat_once(name: str) -> None:
    """写一次心跳（当前 UTC 时间戳）；Redis 故障静默跳过。"""

    with contextlib.suppress(Exception):
        await redis_client.set(f"worker:heartbeat:{name}", datetime.now(UTC).isoformat(), ex=60)


async def start_heartbeat(name: str) -> asyncio.Task[None]:
    """启动周期心跳任务，随调用方事件循环结束而取消。"""

    async def _loop() -> None:
        while True:
            await beat_once(name)
            await asyncio.sleep(BEAT_INTERVAL_SECONDS)

    return asyncio.create_task(_loop())
