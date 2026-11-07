"""Agent 工具审批与用户输入恢复服务。"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from opentelemetry import trace
from opentelemetry.trace import Link
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.metrics import AGENT_APPROVAL_WAIT_SECONDS
from app.models.agent_run import AgentRun, AgentRunStatus, AgentStep, AgentStepKind, AgentStepStatus
from app.models.approval import ApprovalRequest, ApprovalRiskLevel, ApprovalStatus
from app.models.tool_runtime import ToolExecution, ToolExecutionStatus
from app.observability.tracing import SPAN_APPROVAL_WAIT, extract_queue_context
from app.services.governance import audit_service


class ApprovalDecision(StrEnum):
    """允许的单次审批决定。"""

    approve = "approve"
    deny = "deny"


class ApprovalError(RuntimeError):
    """审批请求不可执行或不存在。"""


class ApprovalNotFoundError(ApprovalError):
    """审批请求不存在或不属于请求租户。"""


class ApprovalAlreadyDecidedError(ApprovalError):
    """审批请求已经被决定。"""


class ApprovalPayloadMismatchError(ApprovalError):
    """执行参数与审批时参数不一致。"""


class ApprovalExpiredError(ApprovalError):
    """审批请求已过期。"""


def sanitize_arguments(arguments: dict[str, object]) -> dict[str, object]:
    """递归移除常见凭证字段，并限制审批预览的大小。"""

    sensitive = {"authorization", "api_key", "apikey", "password", "secret", "token", "credential"}

    def clean(value: object, key: str | None = None) -> object:
        if key is not None and key.lower() in sensitive:
            return "[redacted]"
        if isinstance(value, dict):
            return {str(k): clean(v, str(k)) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value[:100]]
        if isinstance(value, str):
            return value[:2000]
        if isinstance(value, (str, int, float, bool)) or value is None:
            return value
        return str(value)[:2000]

    result = clean(arguments)
    return result if isinstance(result, dict) else {}


def payload_hash(arguments: dict[str, object]) -> str:
    """返回规范化原始参数的 SHA-256 哈希，不把凭证写入持久化字段。"""

    encoded = json.dumps(
        arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _record_approval_wait(request: ApprovalRequest, decided_at: datetime) -> None:
    """记录用户从收到审批到做出决定的等待时长。

    ``created_at`` 由数据库 server_default 填充：未落库的内存请求上它还不存在，
    而 flush 过但未刷新的实例上直接取属性会在异步上下文里触发同步懒加载
    （MissingGreenlet），因此只读实例字典里已有的值，取不到就不记录 —— 指标
    绝不能让审批本身失败。
    """

    created_at = request.__dict__.get("created_at")
    if isinstance(created_at, datetime) and created_at.tzinfo is not None:
        AGENT_APPROVAL_WAIT_SECONDS.observe((decided_at - created_at).total_seconds())


class ApprovalService:
    """提供租户隔离、单次决定和精确参数绑定的审批操作。"""

    def __init__(self, *, default_ttl_seconds: int = 300) -> None:
        if default_ttl_seconds <= 0:
            raise ValueError("default_ttl_seconds must be positive")
        self.default_ttl_seconds = default_ttl_seconds
        self._memory: dict[uuid.UUID, ApprovalRequest] = {}
        self._contexts: dict[uuid.UUID, tuple[AgentRun, AgentStep]] = {}

    async def create_request(
        self,
        *,
        run: AgentRun,
        step: AgentStep,
        tool_name: str,
        arguments: dict[str, object],
        risk_level: ApprovalRiskLevel | str,
        execution_location: str,
        action_summary: str,
        db: AsyncSession | None = None,
        expires_at: datetime | None = None,
    ) -> ApprovalRequest:
        """创建绑定调用上下文的 pending 审批请求。"""

        safe_args = sanitize_arguments(arguments)
        request = ApprovalRequest(
            id=uuid.uuid4(),
            run_id=run.id,
            step_id=step.id,
            user_id=run.user_id,
            tenant_id=run.tenant_id,
            tool_name=tool_name,
            execution_location=execution_location,
            risk_level=ApprovalRiskLevel(risk_level),
            action_summary=action_summary[:500],
            arguments_preview=safe_args,
            payload_hash=payload_hash(arguments),
            status=ApprovalStatus.pending,
            expires_at=expires_at
            or datetime.now(UTC) + timedelta(seconds=self.default_ttl_seconds),
        )
        self._memory[request.id] = request
        self._contexts[request.id] = (run, step)
        if db is not None:
            db.add(request)
            await db.flush()
            await audit_service.record(
                db,
                action="approval.create",
                actor_user_id=run.user_id,
                tenant_id=run.tenant_id,
                resource_type="approval",
                resource_id=str(request.id),
                outcome="success",
                detail={"tool": tool_name, "risk": request.risk_level.value},
            )
        return request

    async def create_tool_request(
        self,
        *,
        user_id: uuid.UUID,
        tenant_id: uuid.UUID,
        tool_execution_id: uuid.UUID,
        tool_name: str,
        arguments: dict[str, object],
        risk_level: ApprovalRiskLevel | str,
        execution_location: str,
        action_summary: str,
        db: AsyncSession,
        expires_at: datetime | None = None,
    ) -> ApprovalRequest:
        """创建不依附 Agent Run 的工具审批，并绑定单次执行记录。"""

        request = ApprovalRequest(
            id=uuid.uuid4(),
            run_id=None,
            step_id=None,
            tool_execution_id=tool_execution_id,
            user_id=user_id,
            tenant_id=tenant_id,
            tool_name=tool_name,
            execution_location=execution_location,
            risk_level=ApprovalRiskLevel(risk_level),
            action_summary=action_summary[:500],
            arguments_preview=sanitize_arguments(arguments),
            payload_hash=payload_hash(arguments),
            status=ApprovalStatus.pending,
            expires_at=expires_at
            or datetime.now(UTC) + timedelta(seconds=self.default_ttl_seconds),
        )
        self._memory[request.id] = request
        db.add(request)
        await db.flush()
        await audit_service.record(
            db,
            action="approval.create",
            actor_user_id=user_id,
            tenant_id=tenant_id,
            resource_type="approval",
            resource_id=str(request.id),
            outcome="success",
            detail={"tool": tool_name, "risk": request.risk_level.value},
        )
        return request

    async def decide(
        self,
        approval_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        decision: ApprovalDecision | str,
        note: str | None = None,
        db: AsyncSession | None = None,
    ) -> ApprovalRequest:
        """执行一次 approve/deny 决定，重复操作始终拒绝。"""

        request = await self._get(approval_id, user_id=user_id, db=db)
        if request.decision_note and request.decision_note.endswith("[consumed]"):
            raise ApprovalAlreadyDecidedError("审批请求已经执行")
        now = datetime.now(UTC)
        if request.status is not ApprovalStatus.pending:
            raise ApprovalAlreadyDecidedError("审批请求已经处理")
        if request.expires_at <= now:
            request.status = ApprovalStatus.expired
            request.decided_at = now
            if db is not None:
                await db.flush()
            raise ApprovalExpiredError("审批请求已过期")
        try:
            resolved = ApprovalDecision(decision)
        except ValueError as error:
            raise ApprovalError("无效审批决定") from error
        request.status = (
            ApprovalStatus.approved
            if resolved is ApprovalDecision.approve
            else ApprovalStatus.denied
        )
        request.decided_at = now
        request.decision_note = note[:500] if note else None
        _record_approval_wait(request, now)
        if db is not None:
            await db.flush()
            await audit_service.record(
                db,
                action="approval.decide",
                actor_user_id=user_id,
                tenant_id=request.tenant_id,
                resource_type="approval",
                resource_id=str(request.id),
                outcome="success",
                detail={"decision": resolved.value, "tool": request.tool_name},
            )
        return request

    async def approve(
        self,
        approval_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        note: str | None = None,
        db: AsyncSession | None = None,
    ) -> ApprovalRequest:
        """批准一次 pending 请求。"""

        return await self.decide(
            approval_id, user_id=user_id, decision=ApprovalDecision.approve, note=note, db=db
        )

    async def deny(
        self,
        approval_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        note: str | None = None,
        db: AsyncSession | None = None,
    ) -> ApprovalRequest:
        """拒绝一次 pending 请求。"""

        return await self.decide(
            approval_id, user_id=user_id, decision=ApprovalDecision.deny, note=note, db=db
        )

    async def expire(
        self, approval_id: uuid.UUID, *, user_id: uuid.UUID, db: AsyncSession | None = None
    ) -> ApprovalRequest:
        """将 pending 请求标记为 expired。"""

        request = await self._get(approval_id, user_id=user_id, db=db)
        if request.status is not ApprovalStatus.pending:
            raise ApprovalAlreadyDecidedError("审批请求已经处理")
        request.status = ApprovalStatus.expired
        request.decided_at = datetime.now(UTC)
        if db is not None:
            await db.flush()
        return request

    async def cancel(
        self, approval_id: uuid.UUID, *, user_id: uuid.UUID, db: AsyncSession | None = None
    ) -> ApprovalRequest:
        """取消 pending 请求；取消也只能发生一次。"""

        request = await self._get(approval_id, user_id=user_id, db=db)
        if request.status is not ApprovalStatus.pending:
            raise ApprovalAlreadyDecidedError("审批请求已经处理")
        request.status = ApprovalStatus.cancelled
        request.decided_at = datetime.now(UTC)
        if db is not None:
            await db.flush()
        return request

    async def authorize_execution(
        self,
        approval_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        tool_name: str,
        arguments: dict[str, object],
        execution_location: str,
        db: AsyncSession | None = None,
    ) -> ApprovalRequest:
        """消费已批准请求，并拒绝任何参数、工具或执行位置替换。"""

        request = await self._get(approval_id, user_id=user_id, db=db)
        if request.decision_note and request.decision_note.endswith("[consumed]"):
            raise ApprovalAlreadyDecidedError("审批请求已经执行")
        if request.status is not ApprovalStatus.approved:
            if request.status is ApprovalStatus.pending and request.expires_at <= datetime.now(UTC):
                request.status = ApprovalStatus.expired
            raise ApprovalError("审批请求未获批准")
        if (
            request.tool_name != tool_name
            or request.execution_location != execution_location
            or request.payload_hash != payload_hash(arguments)
        ):
            raise ApprovalPayloadMismatchError("审批参数或执行位置不匹配")
        request.decision_note = (request.decision_note or "")[:450] + " [consumed]"
        if db is not None:
            await db.flush()
        return request

    async def resolve_tool_execution(
        self,
        request: ApprovalRequest,
        *,
        user_id: uuid.UUID,
        db: AsyncSession,
    ) -> ToolExecution:
        """把独立工具审批的决定同步到绑定执行记录。"""

        if request.user_id != user_id or request.tool_execution_id is None:
            raise ApprovalNotFoundError("工具审批请求不存在")
        execution = await db.scalar(
            select(ToolExecution).where(
                ToolExecution.id == request.tool_execution_id,
                ToolExecution.user_id == user_id,
            )
        )
        if execution is None:
            raise ApprovalNotFoundError("工具执行记录不存在")
        if request.status is ApprovalStatus.approved:
            if execution.status is not ToolExecutionStatus.waiting:
                raise ApprovalError("工具执行当前不可恢复")
            execution.status = ToolExecutionStatus.queued
            execution.error_code = None
            execution.error_message = None
        elif request.status is ApprovalStatus.denied:
            if execution.status is not ToolExecutionStatus.waiting:
                raise ApprovalError("工具执行当前不可取消")
            execution.status = ToolExecutionStatus.cancelled
            execution.error_code = "TOOL_APPROVAL_DENIED"
            execution.error_message = "用户拒绝了工具执行审批"
            execution.finished_at = datetime.now(UTC)
            execution.result_json = {
                "status": "cancelled",
                "summary": "工具执行审批被拒绝",
                "data": None,
                "artifacts": [],
                "citations": [],
                "metrics": {"duration_ms": 0, "output_bytes": 0},
                "error": {
                    "code": "TOOL_APPROVAL_DENIED",
                    "message": "用户拒绝了工具执行审批",
                },
            }
        else:
            raise ApprovalError("审批请求尚未形成可执行决定")
        await db.flush()
        return execution

    async def resume_after_decision(
        self,
        request: ApprovalRequest,
        *,
        user_id: uuid.UUID,
        db: AsyncSession | None = None,
    ) -> AgentRun:
        """根据一次审批决定恢复或终止关联 Run。"""

        if request.user_id != user_id:
            raise ApprovalNotFoundError("审批请求不存在")
        if db is None:
            context = self._contexts.get(request.id)
            run, step = context if context is not None else (None, None)
        else:
            run = await db.get(AgentRun, request.run_id)
            step = await db.get(AgentStep, request.step_id)
        if run is None or step is None or run.user_id != user_id:
            raise ApprovalNotFoundError("审批请求关联的 Run 不存在")
        if run.status is not AgentRunStatus.waiting_approval:
            raise ApprovalError("Run 当前不等待审批")
        if request.status is ApprovalStatus.approved:
            step.status = AgentStepStatus.succeeded
            run.status = AgentRunStatus.queued
            run.error_code = None
            run.error_message = None
        elif request.status is ApprovalStatus.denied:
            step.status = AgentStepStatus.cancelled
            run.status = AgentRunStatus.cancelled
            run.error_code = "APPROVAL_DENIED"
            run.error_message = "用户拒绝了工具执行审批"
        else:
            raise ApprovalError("审批请求尚未形成可执行决定")
        if db is not None:
            await db.flush()
        if request.created_at is not None and request.decided_at is not None:
            current = trace.get_current_span().get_span_context()
            waiting = trace.get_tracer(__name__).start_span(
                SPAN_APPROVAL_WAIT,
                context=extract_queue_context(run.trace_context),
                links=[Link(current)] if current.is_valid else [],
                start_time=int(request.created_at.timestamp() * 1_000_000_000),
                attributes={
                    "run_id": str(run.id),
                    "approval_id": str(request.id),
                    "tool": request.tool_name,
                    "status": request.status.value,
                },
            )
            waiting.end(end_time=int(request.decided_at.timestamp() * 1_000_000_000))
        return run

    async def submit_input(
        self,
        *,
        run: AgentRun,
        user_id: uuid.UUID,
        answer: str,
        db: AsyncSession | None = None,
    ) -> AgentRun:
        """恢复 waiting_input Run，并记录脱敏后的用户回答。"""

        if run.user_id != user_id:
            raise ApprovalNotFoundError("Run 不属于当前用户")
        if run.status is not AgentRunStatus.waiting_input:
            raise ApprovalError("Run 当前不等待用户输入")
        if not answer.strip():
            raise ApprovalError("用户输入不能为空")
        step = AgentStep(
            id=uuid.uuid4(),
            run_id=run.id,
            sequence=(run.current_step or 0) + 1,
            kind=AgentStepKind.user_input,
            status=AgentStepStatus.succeeded,
            input_json={"answer": answer[:20_000]},
        )
        run.steps.append(step)
        run.current_step = (run.current_step or 0) + 1
        run.status = AgentRunStatus.queued
        if db is not None:
            db.add(step)
            await db.flush()
        return run

    async def _get(
        self, approval_id: uuid.UUID, *, user_id: uuid.UUID, db: AsyncSession | None
    ) -> ApprovalRequest:
        request: ApprovalRequest | None = None
        if db is not None:
            request = await db.scalar(
                select(ApprovalRequest).where(ApprovalRequest.id == approval_id).with_for_update()
            )
        if request is None:
            request = self._memory.get(approval_id)
        if request is None or request.user_id != user_id:
            raise ApprovalNotFoundError("审批请求不存在")
        return request
