"""只读 Agent 运维摘要 API。"""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from app.api.deps import DB, require_permission
from app.models.agent_run import AgentRun
from app.services.agent.metrics import hash_user_id

router = APIRouter(
    prefix="/admin/agent-runs",
    tags=["admin-agent"],
    dependencies=[Depends(require_permission("admin.runs:read"))],
)


@router.get("")
async def list_agent_run_summaries(db: DB) -> list[dict[str, object]]:
    rows = await db.scalars(select(AgentRun).order_by(AgentRun.created_at.desc()).limit(100))
    return [
        {
            "id": str(run.id),
            "status": run.status.value,
            "model": run.model,
            "createdAt": run.created_at,
            "currentStep": run.current_step,
            "errorCode": run.error_code,
        }
        for run in rows
    ]


@router.get("/{run_id}")
async def get_agent_run_summary(run_id: uuid.UUID, db: DB) -> dict[str, object]:
    run = await db.scalar(select(AgentRun).where(AgentRun.id == run_id))
    if run is None:
        raise HTTPException(status_code=404, detail="Agent run not found")
    return {
        "id": str(run.id),
        "userIdHash": hash_user_id(run.user_id),
        "status": run.status.value,
        "model": run.model,
        "currentStep": run.current_step,
        "errorCode": run.error_code,
        "createdAt": run.created_at,
        "updatedAt": run.updated_at,
    }
