"""运营后台审批与自动化视图（phase-8 §4，只读）。"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy import func, select

from app.api.deps import DB, require_permission
from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.approval import ApprovalRequest
from app.models.automation import Automation, AutomationRun

router = APIRouter(tags=["admin"])


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


# ------------------------------------------------------------------ approvals
approvals = APIRouter(
    prefix="/admin/approvals",
    dependencies=[Depends(require_permission("admin.approvals:read"))],
)


class ApprovalRow(_CamelModel):
    """跨用户审批视图；只带工具名与风险，不带参数预览（脱敏红线）。"""

    id: uuid.UUID
    user_id: uuid.UUID
    tool_name: str
    risk_level: str
    status: str
    created_at: str
    decided_at: str | None


class ApprovalListResponse(_CamelModel):
    approvals: list[ApprovalRow]
    total: int


@approvals.get("", response_model=ApprovalListResponse)
async def list_approvals(
    db: DB, status: str = "", limit: int = 100, offset: int = 0
) -> ApprovalListResponse:
    stmt = select(ApprovalRequest)
    if status:
        stmt = stmt.where(ApprovalRequest.status == status)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (
            await db.execute(
                stmt.order_by(ApprovalRequest.created_at.desc())
                .limit(min(limit, 200))
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return ApprovalListResponse(
        approvals=[
            ApprovalRow(
                id=r.id,
                user_id=r.user_id,
                tool_name=r.tool_name,
                risk_level=r.risk_level.value,
                status=r.status.value,
                created_at=r.created_at.isoformat(),
                decided_at=r.decided_at.isoformat() if r.decided_at else None,
            )
            for r in rows
        ],
        total=int(total),
    )


# ------------------------------------------------------------------ automations
automations = APIRouter(
    prefix="/admin/automations",
    dependencies=[Depends(require_permission("admin.automations:read"))],
)


class AutomationRow(_CamelModel):
    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    status: str
    runs: int
    succeeded: int


class AutomationListResponse(_CamelModel):
    automations: list[AutomationRow]


@automations.get("", response_model=AutomationListResponse)
async def list_automations(db: DB, limit: int = 100) -> AutomationListResponse:
    rows = (
        await db.execute(
            select(
                Automation,
                func.count(AutomationRun.id),
                func.sum(
                    func.case(
                        (
                            AgentRun.status == AgentRunStatus.succeeded,
                            1,
                        ),
                        else_=0,
                    )
                ),
            )
            .outerjoin(AutomationRun, AutomationRun.automation_id == Automation.id)
            .outerjoin(AgentRun, AutomationRun.agent_run_id == AgentRun.id)
            .group_by(Automation.id)
            .order_by(Automation.created_at.desc())
            .limit(min(limit, 200))
        )
    ).all()
    return AutomationListResponse(
        automations=[
            AutomationRow(
                id=a.id,
                user_id=a.user_id,
                name=a.name,
                status=a.status.value,
                runs=int(runs or 0),
                succeeded=int(ok or 0),
            )
            for a, runs, ok in rows
        ]
    )


_ = Any
