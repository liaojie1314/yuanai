"""Agent Run 创建入口的功能开关判定。"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.user import User
from app.services.governance import flag_service


def _env_gate(user_id: uuid.UUID) -> bool:
    """env 引导闸：agent_enabled 全开，否则按白名单放行（保留旧语义）。"""

    if settings.agent_enabled:
        return True
    allowed = {
        item.strip() for item in settings.agent_allowlist_user_ids.split(",") if item.strip()
    }
    return str(user_id) in allowed


async def is_agent_enabled_for(db: AsyncSession, user: User) -> bool:
    """返回当前用户是否允许创建新的 Agent Run（env && DB 双闸）。

    依次检查 env 引导闸、全局/个人 flag 与个人暂停列；动态暂停保留拒绝证据。
    """

    if not _env_gate(user.id):
        return False
    if await flag_service.agent_paused(db, user):
        await flag_service.record_denial(
            db,
            kind="kill_switch",
            user=user,
            subject_type="run",
            subject_id=str(user.id),
            code="AGENT_PAUSED",
        )
        return False
    return True
