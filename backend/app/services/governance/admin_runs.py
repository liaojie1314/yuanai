"""运营运行摘要的数据库查询与脱敏映射。"""

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun, AgentRunStatus
from app.schemas.admin_runs import AdminRunDetail, AdminRunSummary
from app.services.agent.metrics import hash_user_id


def _summary(run: AgentRun) -> AdminRunSummary:
    return AdminRunSummary(
        id=run.id,
        status=run.status.value,
        model=run.model,
        created_at=run.created_at.isoformat(),
        current_step=run.current_step,
        error_code=run.error_code,
    )


async def list_runs(
    db: AsyncSession, limit: int, offset: int, status: AgentRunStatus | None
) -> list[AdminRunSummary]:
    """按创建时间分页查询并可按真实运行状态过滤。"""
    statement = select(AgentRun)
    if status is not None:
        statement = statement.where(AgentRun.status == status)
    rows = await db.scalars(
        statement.order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return [_summary(run) for run in rows]


async def get_run(db: AsyncSession, run_id: uuid.UUID) -> AdminRunDetail:
    """查询单条脱敏概要，详细授权内容走独立诊断服务。"""
    run = await db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(404, "Agent run not found")
    return AdminRunDetail(
        **_summary(run).model_dump(),
        user_id_hash=hash_user_id(run.user_id),
        updated_at=run.updated_at.isoformat(),
    )
