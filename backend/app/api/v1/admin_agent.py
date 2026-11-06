"""只读 Agent 运维摘要入口。"""

import uuid

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, require_permission
from app.models.agent_run import AgentRunStatus
from app.schemas.admin_runs import AdminRunDetail, AdminRunSummary
from app.services.governance import admin_runs

router = APIRouter(
    prefix="/admin/agent-runs",
    tags=["admin-agent"],
    dependencies=[Depends(require_permission("admin.runs:read"))],
)


@router.get("", response_model=list[AdminRunSummary])
async def list_agent_run_summaries(
    db: DB,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    status: AgentRunStatus | None = None,
) -> list[AdminRunSummary]:
    """返回分页运行摘要。"""
    return await admin_runs.list_runs(db, limit, offset, status)


@router.get("/{run_id}", response_model=AdminRunDetail)
async def get_agent_run_summary(run_id: uuid.UUID, db: DB) -> AdminRunDetail:
    """返回单条脱敏运行摘要。"""
    return await admin_runs.get_run(db, run_id)
