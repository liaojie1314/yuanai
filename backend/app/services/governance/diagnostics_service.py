"""诊断包的唯一内容出口：授权、最小化与已提交访问审计。"""

import hashlib
import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import (
    AgentEvent,
    AgentModelCall,
    AgentRun,
    AgentRunStatus,
    AgentStep,
    AgentStepKind,
    AgentStepStatus,
)
from app.models.assistant import Assistant
from app.models.audit import AuditEvent
from app.models.tool_runtime import ToolExecution, ToolExecutionStatus
from app.models.user import User
from app.schemas.governance_diagnostics import (
    DiagnosticResponse,
    DiagnosticRunInfo,
    DiagnosticStepItem,
    DiagnosticTimelineItem,
    DiagnosticToolItem,
    RetryResponse,
)
from app.services.agent.access import is_agent_enabled_for
from app.services.agent.approval_service import payload_hash, sanitize_arguments
from app.services.governance import (
    audit_service,
    break_glass_service,
    budget_service,
    model_registry_service,
)
from app.services.governance.rbac_service import has_permission
from app.services.tool_runtime_service import ToolRuntimeService, decrypt_execution_arguments
from app.tools.contracts import SideEffect, ToolRegistrationError, ToolRisk


def _hash(value: object) -> str | None:
    if value is None:
        return None
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _structure(value: dict[str, object] | None) -> dict[str, str]:
    return {key: type(item).__name__ for key, item in (value or {}).items()}


def _preview(value: dict[str, object]) -> dict[str, object]:
    """既有预览再移除凭证引用、密文与嵌套敏感字段，永不解密参数。"""

    def clean(item: object) -> object:
        if isinstance(item, dict):
            return {
                key: "[redacted]"
                if any(
                    part in key.lower()
                    for part in (
                        "secret",
                        "encrypted",
                        "password",
                        "credential",
                        "token",
                        "cookie",
                        "api_key",
                    )
                )
                else clean(child)
                for key, child in item.items()
            }
        if isinstance(item, list):
            return [clean(child) for child in item]
        return item

    safe = clean(sanitize_arguments(value))
    return safe if isinstance(safe, dict) else {}


async def get_diagnostic(db: AsyncSession, run_id: uuid.UUID, actor: User) -> DiagnosticResponse:
    """授权行锁与审计提交串行化读取/撤销，提交成功才返回正文快照。"""
    run = await db.get(AgentRun, run_id)
    if run is None:
        raise LookupError("AGENT_RUN_NOT_FOUND")
    events = (
        await db.scalars(
            select(AgentEvent)
            .where(
                AgentEvent.run_id == run.id,
            )
            .order_by(AgentEvent.sequence)
        )
    ).all()
    steps = (
        await db.scalars(
            select(AgentStep)
            .where(
                AgentStep.run_id == run.id,
            )
            .order_by(AgentStep.sequence)
        )
    ).all()
    tools = (
        await db.scalars(
            select(ToolExecution)
            .where(
                ToolExecution.run_id == run.id,
            )
            .order_by(ToolExecution.created_at)
        )
    ).all()
    settled_cost = await db.scalar(
        select(func.coalesce(func.sum(AgentModelCall.cost_cny), 0)).where(
            AgentModelCall.run_id == run.id,
            AgentModelCall.settled.is_(True),
        )
    )
    allowed = await break_glass_service.diagnostic_allowed_fields(
        db,
        user_id=run.user_id,
        run_id=run.id,
        actor=actor,
    )
    result = DiagnosticResponse(
        content_expires_at=db.info.pop("diagnostic_content_expires_at", None),
        run=DiagnosticRunInfo(
            id=run.id,
            status=run.status.value,
            model=run.model,
            requested_model=run.requested_model,
            estimated_cost_cny=float(settled_cost or 0),
            error_code=run.error_code,
            error_message_hash=_hash(run.error_message),
            goal_hash=_hash(run.goal) or "",
            goal_structure="str",
            model_route_reason=run.model_route_reason,
            policy_version_ids=run.policy_version_ids,
            reserved_tokens=run.reserved_tokens,
            reserved_cost_cny=float(run.reserved_cost_cny),
            queued_at=run.queued_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
        ),
        timeline=[
            DiagnosticTimelineItem(
                sequence=row.sequence,
                event_type=row.event_type,
                created_at=row.created_at,
            )
            for row in events
        ],
        steps=[
            DiagnosticStepItem(
                sequence=row.sequence,
                kind=row.kind.value,
                status=row.status.value,
                error_code=row.error_code,
                error_message_hash=_hash(row.error_message),
                input_hash=_hash(row.input_json),
                input_structure=_structure(row.input_json),
                output_hash=_hash(row.output_json),
                output_structure=_structure(row.output_json),
                started_at=row.started_at,
                finished_at=row.finished_at,
            )
            for row in steps
        ],
        tools=[
            DiagnosticToolItem(
                id=row.id,
                tool_name=row.tool_name,
                status=row.status.value,
                arguments_hash=row.arguments_hash,
                arguments_structure=_structure(row.arguments_preview),
                arguments_preview=_preview(row.arguments_preview)
                if "arguments" in allowed
                else None,
                error_code=row.error_code,
                error_message_hash=_hash(row.error_message),
                result_hash=_hash(row.result_json),
                result_structure=_structure(row.result_json),
                node_id=row.node_id,
                side_effect=row.side_effect,
            )
            for row in tools
        ],
    )
    # 行锁保持到访问审计提交；撤销先提交时本次查询只能得到哈希。
    await break_glass_service.commit_and_notify(db)
    return result


class DiagnosticRetryError(ValueError):
    """安全重试拒绝码，不携带原始工具参数。"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def retry_step(
    db: AsyncSession,
    run_id: uuid.UUID,
    sequence: int,
    actor: User,
) -> RetryResponse:
    """在新 Run/Step 中执行原云端只读工具，绝不重新调用模型或重放其他步骤。"""
    if not has_permission(actor.role, "admin.dlq:operate"):
        raise DiagnosticRetryError("RETRY_FORBIDDEN")
    source = await db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
    if source is None:
        raise LookupError("AGENT_RUN_NOT_FOUND")
    step = await db.scalar(
        select(AgentStep).where(
            AgentStep.run_id == source.id,
            AgentStep.sequence == sequence,
        )
    )
    if step is None:
        raise LookupError("AGENT_STEP_NOT_FOUND")
    owner = await db.get(User, source.user_id)
    assistant = await db.get(Assistant, source.assistant_id)
    if (
        owner is None
        or not owner.is_active
        or owner.tenant_id != source.tenant_id
        or assistant is None
        or assistant.user_id != owner.id
        or assistant.tenant_id != owner.tenant_id
    ):
        raise DiagnosticRetryError("RETRY_FORBIDDEN")
    key = f"diag-retry:{step.id}"
    existing = await db.scalar(
        select(AgentRun).where(
            AgentRun.user_id == owner.id,
            AgentRun.idempotency_key == key,
        )
    )
    if existing is not None:
        evidence = await db.scalar(
            select(AuditEvent.id)
            .where(
                AuditEvent.action == "admin.run.retry",
                AuditEvent.resource_id == str(existing.id),
            )
            .limit(1)
        )
        if existing.parent_run_id != source.id or evidence is None:
            raise DiagnosticRetryError("RETRY_NOT_IDEMPOTENT")
        return RetryResponse(run_id=existing.id, status=existing.status.value)
    executions = list(
        await db.scalars(select(ToolExecution).where(ToolExecution.step_id == step.id))
    )
    if (
        source.status != AgentRunStatus.failed
        or step.status != AgentStepStatus.failed
        or len(executions) != 1
    ):
        raise DiagnosticRetryError("RETRY_NOT_IDEMPOTENT")
    execution = executions[0]
    runtime = ToolRuntimeService()
    try:
        spec = runtime.registry.get_spec(execution.tool_name)
    except ToolRegistrationError as error:
        raise DiagnosticRetryError("RETRY_NOT_IDEMPOTENT") from error
    if (
        not execution.idempotency_key
        or execution.status != ToolExecutionStatus.failed
        or execution.user_id != owner.id
        or execution.tenant_id != owner.tenant_id
        or execution.run_id != source.id
        or execution.execution_location != "cloud"
        or execution.node_id is not None
        or execution.mcp_server_id is not None
        or spec.version != execution.tool_version
        or not spec.idempotent
        or spec.risk_level != ToolRisk.read
        or spec.side_effect != SideEffect.none
        or execution.side_effect != "none"
        or execution.risk_level != "read"
        or not execution.arguments_encrypted
    ):
        raise DiagnosticRetryError("RETRY_NOT_IDEMPOTENT")
    unknown = await db.scalar(
        select(AgentModelCall.id)
        .where(
            AgentModelCall.run_id == source.id,
            AgentModelCall.settled.is_(False),
        )
        .limit(1)
    )
    if source.reserved_tokens or source.reserved_cost_cny or unknown is not None:
        raise DiagnosticRetryError("RETRY_MANUAL_RECONCILIATION")
    try:
        arguments = decrypt_execution_arguments(execution.id, execution.arguments_encrypted)
        runtime.registry.validate_arguments(execution.tool_name, arguments)
    except (ValueError, RuntimeError) as error:
        raise DiagnosticRetryError("RETRY_NOT_IDEMPOTENT") from error
    if payload_hash(arguments) != execution.arguments_hash:
        raise DiagnosticRetryError("RETRY_NOT_IDEMPOTENT")
    if not await is_agent_enabled_for(db, owner):
        raise DiagnosticRetryError("AGENT_PAUSED")
    await budget_service.check_budget_gate(db, owner)
    replacement = AgentRun(
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        assistant_id=assistant.id,
        conversation_id=source.conversation_id,
        parent_run_id=source.id,
        goal=source.goal,
        model=source.requested_model or source.model,
        requested_model=source.requested_model or source.model,
        status=AgentRunStatus.running,
        max_steps=1,
        current_step=1,
        idempotency_key=key,
        started_at=datetime.now(UTC),
    )
    await model_registry_service.prepare_run(db, replacement, owner)
    db.add(replacement)
    await db.flush()
    new_step = AgentStep(
        run_id=replacement.id,
        sequence=1,
        kind=AgentStepKind.tool,
        status=AgentStepStatus.running,
        started_at=datetime.now(UTC),
    )
    db.add(new_step)
    await db.flush()
    new_execution = await runtime.create_execution(
        db=db,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        tool_name=execution.tool_name,
        arguments=arguments,
        execution_location="cloud",
        run_id=replacement.id,
        step_id=new_step.id,
        idempotency_key=key,
    )
    if new_execution.run_id != replacement.id or new_execution.step_id != new_step.id:
        raise DiagnosticRetryError("RETRY_NOT_IDEMPOTENT")
    await runtime.execute(new_execution, arguments=arguments, db=db)
    succeeded = new_execution.status == ToolExecutionStatus.succeeded
    replacement.status = AgentRunStatus.succeeded if succeeded else AgentRunStatus.failed
    new_step.status = AgentStepStatus.succeeded if succeeded else AgentStepStatus.failed
    replacement.finished_at = new_step.finished_at = datetime.now(UTC)
    replacement.error_code = new_step.error_code = new_execution.error_code
    replacement.error_message = new_step.error_message = new_execution.error_message
    new_step.output_json = {"tool_execution_id": str(new_execution.id)}
    db.add(
        AgentEvent(
            run_id=replacement.id,
            sequence=1,
            event_type="run_completed" if succeeded else "run_failed",
            payload={"retry_source_run_id": str(source.id), "retry_source_step": sequence},
        )
    )
    await audit_service.record(
        db,
        action="admin.run.retry",
        actor=actor,
        resource_type="agent_run",
        resource_id=str(replacement.id),
        detail={
            "source_run_id": str(source.id),
            "source_step": sequence,
            "tool": execution.tool_name,
            "arguments_hash": execution.arguments_hash,
        },
    )
    # 仅只读步骤在同一事务内执行；进程中断会回滚，不向模型队列投递中间态。
    await db.commit()
    return RetryResponse(run_id=replacement.id, status=replacement.status.value)
