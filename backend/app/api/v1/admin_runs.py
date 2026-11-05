"""Run 诊断与失败重试的运营 API。

诊断默认只给哈希与摘要；仅当目标用户存在生效的紧急窗口或本人主动授权、
且字段在授权清单内时，才附上脱敏参数预览。重试有幂等门槛：只有失败
Run 且对应工具执行带幂等键才允许重新入队，绝不提供强制标记成功的出口。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from redis.exceptions import RedisError
from sqlalchemy import select

from app.api.deps import DB, CurrentUser, require_permission
from app.models.agent_run import AgentEvent, AgentRun, AgentRunStatus, AgentStep
from app.models.tool_runtime import ToolExecution
from app.services.agent.queue import AgentQueue
from app.services.governance import audit_service, break_glass_service

router = APIRouter(prefix="/admin/agent-runs", tags=["admin"])

_REDIS_ERRORS = (OSError, RuntimeError, TimeoutError)


class DiagnosticRunInfo(BaseModel):
    """诊断响应中的 Run 概要。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: uuid.UUID
    status: str
    model: str
    requested_model: str | None
    estimated_cost_cny: float
    error_code: str | None
    error_message: str | None
    queued_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None


class DiagnosticTimelineItem(BaseModel):
    """时间线上的单个状态机事件（不含事件正文）。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    sequence: int
    event_type: str
    created_at: datetime


class DiagnosticStepItem(BaseModel):
    """步骤摘要（只有元数据与错误码）。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    sequence: int
    kind: str
    status: str
    error_code: str | None
    started_at: datetime | None
    finished_at: datetime | None


class DiagnosticToolItem(BaseModel):
    """工具执行摘要：名称与参数哈希恒有，参数预览仅在授权字段命中时出现。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: uuid.UUID
    tool_name: str
    status: str
    arguments_hash: str
    arguments_preview: dict[str, Any] | None = None


class DiagnosticResponse(BaseModel):
    """Run 诊断包：时间线 + 步骤摘要 + 工具摘要 + 成本。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    run: DiagnosticRunInfo
    timeline: list[DiagnosticTimelineItem]
    steps: list[DiagnosticStepItem]
    tools: list[DiagnosticToolItem]


class RetryResponse(BaseModel):
    """重试受理结果：Run 回到排队态。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    run_id: uuid.UUID
    status: str


def _conflict_not_idempotent() -> HTTPException:
    """重试幂等门槛统一的 409。"""

    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "RETRY_NOT_IDEMPOTENT",
            "message": "仅失败且工具执行带幂等键的 Run 可重试",
        },
    )


@router.get(
    "/{run_id}/diagnostic",
    response_model=DiagnosticResponse,
    response_model_exclude_none=True,
    dependencies=[Depends(require_permission("diag.run:read"))],
)
async def get_run_diagnostic(run_id: uuid.UUID, db: DB) -> DiagnosticResponse:
    """返回 Run 的脱敏诊断包；参数正文仅在授权窗口命中清单字段时给出。"""

    run = await db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "AGENT_RUN_NOT_FOUND", "message": "Run 不存在"},
        )
    allowed_fields = await break_glass_service.diagnostic_allowed_fields(
        db, user_id=run.user_id, run_id=run.id
    )
    events = (
        (
            await db.execute(
                select(AgentEvent)
                .where(AgentEvent.run_id == run.id)
                .order_by(AgentEvent.sequence)
            )
        )
        .scalars()
        .all()
    )
    steps = (
        (
            await db.execute(
                select(AgentStep).where(AgentStep.run_id == run.id).order_by(AgentStep.sequence)
            )
        )
        .scalars()
        .all()
    )
    executions = (
        (
            await db.execute(
                select(ToolExecution)
                .where(ToolExecution.run_id == run.id)
                .order_by(ToolExecution.created_at)
            )
        )
        .scalars()
        .all()
    )
    arguments_unlocked = "arguments" in allowed_fields
    return DiagnosticResponse(
        run=DiagnosticRunInfo(
            id=run.id,
            status=str(run.status.value),
            model=run.model,
            requested_model=run.requested_model,
            estimated_cost_cny=float(run.estimated_cost_cny),
            error_code=run.error_code,
            error_message=run.error_message,
            queued_at=run.queued_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
        ),
        timeline=[
            DiagnosticTimelineItem(
                sequence=event.sequence, event_type=event.event_type, created_at=event.created_at
            )
            for event in events
        ],
        steps=[
            DiagnosticStepItem(
                sequence=step.sequence,
                kind=str(step.kind.value),
                status=str(step.status.value),
                error_code=step.error_code,
                started_at=step.started_at,
                finished_at=step.finished_at,
            )
            for step in steps
        ],
        tools=[
            DiagnosticToolItem(
                id=execution.id,
                tool_name=execution.tool_name,
                status=str(execution.status.value),
                arguments_hash=execution.arguments_hash,
                # 默认不带参数正文；授权命中才附上库内已有的脱敏预览
                arguments_preview=execution.arguments_preview if arguments_unlocked else None,
            )
            for execution in executions
        ],
    )


@router.post(
    "/{run_id}/steps/{sequence}/retry",
    response_model=RetryResponse,
    status_code=202,
    dependencies=[Depends(require_permission("admin.runs:read"))],
)
async def retry_failed_step(
    run_id: uuid.UUID, sequence: int, current_user: CurrentUser, db: DB
) -> RetryResponse:
    """把满足幂等条件的失败 Run 置回排队并重新入队。

    门槛：Run 处于 failed 且失败步骤对应的工具执行带幂等键；不满足一律
    409，绝不静默重放有副作用的执行，也不存在强制标记成功的出口。
    """

    run = await db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "AGENT_RUN_NOT_FOUND", "message": "Run 不存在"},
        )
    step = await db.scalar(
        select(AgentStep).where(AgentStep.run_id == run_id, AgentStep.sequence == sequence)
    )
    if step is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "AGENT_STEP_NOT_FOUND", "message": "步骤不存在"},
        )
    if run.status is not AgentRunStatus.failed:
        raise _conflict_not_idempotent()
    execution = await db.scalar(
        select(ToolExecution)
        .where(ToolExecution.step_id == step.id, ToolExecution.idempotency_key.is_not(None))
        .limit(1)
    )
    if execution is None:
        raise _conflict_not_idempotent()
    run.status = AgentRunStatus.queued
    queued_status = str(run.status.value)
    await db.flush()
    await audit_service.record(
        db,
        action="admin.run.retry",
        actor=current_user,
        resource_type="agent_run",
        resource_id=str(run.id),
        detail={"sequence": sequence, "tool": execution.tool_name, "idempotency": True},
    )
    await db.commit()
    await _enqueue(run.user_id, run.id)
    return RetryResponse(run_id=run.id, status=queued_status)


async def _enqueue(user_id: uuid.UUID, run_id: uuid.UUID) -> None:
    """尽力入队；队列不可用时不影响重试结果，恢复机制会补投。"""

    try:
        await AgentQueue().enqueue(user_id, run_id)
    except (OSError, RuntimeError, TimeoutError, RedisError):
        return
