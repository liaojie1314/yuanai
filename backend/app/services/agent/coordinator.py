"""有界 Agent model/tool coordinator。"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol

from opentelemetry import trace
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.metrics import (
    AGENT_ESTIMATED_COST_USD,
    AGENT_RUN_DURATION_SECONDS,
    AGENT_RUNS_TOTAL,
    AGENT_STEPS_PER_RUN,
    AGENT_TOKENS_TOTAL,
    AGENT_TOOL_CALLS_TOTAL,
)
from app.models.agent_run import (
    AgentRun,
    AgentRunStatus,
    AgentStep,
    AgentStepKind,
    AgentStepStatus,
)
from app.models.approval import ApprovalRequest, ApprovalRiskLevel
from app.models.budget import UserBudget
from app.models.conversation import Conversation
from app.models.message import Message, MessageRole
from app.models.tenant import Tenant
from app.models.tool_runtime import ToolExecution, ToolExecutionStatus
from app.models.user import User
from app.observability.tracing import (
    SPAN_AGENT_RUN,
    SPAN_CONTEXT_BUILD,
    SPAN_MODEL_CALL,
    SPAN_POLICY_EVALUATE,
    SPAN_TOOL_EXECUTE,
    current_trace_context,
    extract_queue_context,
    validate_trace_context,
)
from app.schemas.knowledge import KnowledgeCitation
from app.schemas.memory import MEMORY_SEARCH_MAX_QUERY_CHARS, MemoryContextItem
from app.services import ai_service
from app.services.agent.approval_service import (
    ApprovalError,
    ApprovalPayloadMismatchError,
    ApprovalService,
)
from app.services.agent.context_builder import AgentContextBuilder
from app.services.agent.errors import AgentCoordinatorError, AgentErrorCode
from app.services.agent.event_service import EventStore
from app.services.agent.metrics import AgentMetrics
from app.services.agent.policy import PolicyDecision, PolicyEngine
from app.services.ai_service import (
    ContentDelta,
    ModelEvent,
    ModelFailed,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallStart,
    UsageDelta,
    maybe_embed_text,
)
from app.services.governance import (
    budget_service,
    cost_service,
    flag_service,
    model_registry_service,
)
from app.services.governance import policy_service as governance_policy
from app.services.knowledge_service import search_accessible_knowledge
from app.services.memory_retrieval import (
    search_active_memories,
    to_context_items,
)
from app.services.secret_store import TenantSecretStore
from app.services.tool_runtime_service import (
    ToolBudgetExceededError,
    ToolRuntimeError,
    ToolRuntimeService,
    select_fresh_node,
)
from app.tools.contracts import (
    ToolContext,
    ToolError,
    ToolErrorCode,
    ToolRegistrationError,
    ToolRisk,
    ToolSpec,
)
from app.tools.registry import ToolRegistry

HARD_MAX_STEPS = 30
DEFAULT_MAX_STEPS = 12
MODEL_TIMEOUT_SECONDS = 60.0
DEFAULT_TOOL_TIMEOUT_SECONDS = 30.0
TERMINAL_RUN_STATUSES = frozenset(
    {AgentRunStatus.succeeded, AgentRunStatus.failed, AgentRunStatus.cancelled}
)


class ModelStream(Protocol):
    """可注入的 provider-neutral 模型流函数。"""

    def __call__(
        self,
        model: str,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]],
        *,
        enable_thinking: bool = False,
        max_output_tokens: int | None = None,
    ) -> AsyncGenerator[ModelEvent, None]: ...


@dataclass(frozen=True, slots=True)
class CoordinatorBudget:
    """一次 Run 的 token、成本（CNY，唯一真源）和墙钟时间预算。"""

    max_tokens: int | None = None
    max_cost_cny: Decimal | None = None
    max_duration_seconds: float | None = 300.0


@dataclass(frozen=True, slots=True)
class CoordinatorResult:
    """coordinator 的稳定结果。"""

    status: AgentRunStatus
    content: str = ""
    error_code: AgentErrorCode | None = None
    error_message: str | None = None


@dataclass
class _PendingToolCall:
    """在一次模型流中聚合工具调用参数。"""

    tool_call_id: str
    name: str
    arguments: str = ""
    ended: bool = False


class AgentCoordinator:
    """执行有界模型/工具循环，不暴露任何 provider SDK 类型。"""

    def __init__(
        self,
        *,
        model_stream: ModelStream | None = None,
        tool_registry: ToolRegistry,
        context_builder: AgentContextBuilder | None = None,
        policy: PolicyEngine | None = None,
        event_store: EventStore | None = None,
        budget: CoordinatorBudget | None = None,
        max_model_retries: int = 2,
        model_timeout_seconds: float = MODEL_TIMEOUT_SECONDS,
        tool_timeout_seconds: float = DEFAULT_TOOL_TIMEOUT_SECONDS,
        approval_service: ApprovalService | None = None,
        metrics: AgentMetrics | None = None,
        tracer: trace.Tracer | None = None,
    ) -> None:
        if max_model_retries < 0:
            raise ValueError("max_model_retries must be non-negative")
        self._model_stream = model_stream or ai_service.stream_agent
        self._tool_registry = tool_registry
        self._policy = policy or PolicyEngine()
        self._context_builder = context_builder or AgentContextBuilder(self._policy)
        self._event_store = event_store
        self._budget = budget or CoordinatorBudget()
        self._enforce_budget = budget is not None or model_stream is None
        self._reserved_call = False
        self._prices: dict[str, float | None] | None = None
        self._effective_policy: governance_policy.EffectivePolicy | None = None
        self._max_model_retries = max_model_retries
        self._model_timeout_seconds = model_timeout_seconds
        self._tool_timeout_seconds = tool_timeout_seconds
        self._approval_service = approval_service or ApprovalService()
        self._metrics = metrics or AgentMetrics()
        # 无 provider 时 get_tracer 返回 no-op tracer，span 创建近似零开销；
        # 测试可注入带 InMemory 导出器的 tracer 断言 span 树。
        self._tracer = tracer or trace.get_tracer(__name__)
        self._tool_runtime = ToolRuntimeService(tool_registry, secret_store=TenantSecretStore())

    async def run(
        self,
        run: AgentRun,
        *,
        db: AsyncSession | None = None,
        user_instructions: str = "",
        persona_fragment: str = "",
        history: Sequence[dict[str, object]] = (),
        cancellation: asyncio.Event | Callable[[], Awaitable[bool]] | None = None,
        enable_thinking: bool = False,
        approval_id: uuid.UUID | None = None,
    ) -> CoordinatorResult:
        """运行一次 bounded loop，并记录本次片段的运行指标。"""

        started = time.monotonic()
        self._elapsed_before = sum(
            max(0.0, (step.finished_at - step.started_at).total_seconds())
            for step in run.steps
            if step.kind in {AgentStepKind.model, AgentStepKind.tool}
            and step.started_at is not None
            and step.finished_at is not None
        )
        if run.started_at is None:
            run.started_at = datetime.now(UTC)
        tokens_before = (run.input_tokens or 0, run.output_tokens or 0)
        cost_before = run.estimated_cost_cny or Decimal("0")
        if db is not None:
            try:
                self._effective_policy = await governance_policy.for_run(db, run)
            except ValueError as error:
                await self._record_runtime_denial(run, db, "policy_denied", str(error))
                return self._failure(run, AgentErrorCode.RUN_NOT_EXECUTABLE, str(error))
            if run.model_prices is None:
                run.model_prices = await model_registry_service.price_for(
                    db, run.model, at=run.created_at
                ) or await model_registry_service.price_for(db, run.model)
            self._prices = run.model_prices
            self._enforce_budget = (
                self._enforce_budget
                or bool(self._effective_policy.rules.get("budgets"))
                or await db.get(UserBudget, str(run.user_id)) is not None
            )
        else:
            self._prices = None
            self._effective_policy = None
        # attributes 只放白名单键（redaction 兜底过滤其余），不含任何正文或凭据。
        persisted_context = validate_trace_context(run.trace_context)
        with self._tracer.start_as_current_span(
            SPAN_AGENT_RUN,
            context=extract_queue_context(persisted_context) if persisted_context else None,
            attributes={
                "run_id": str(run.id),
                "model": run.model,
            },
        ) as run_span:
            if run_span.is_recording() and db is not None:
                namespace = await db.scalar(
                    select(Tenant.namespace).where(Tenant.id == run.tenant_id)
                )
                if namespace is not None:
                    run_span.set_attribute("tenant.namespace", namespace)
            elif db is None:
                run_span.set_attribute("tenant_id", str(run.tenant_id))
            if persisted_context is None:
                run.trace_context = current_trace_context()
            result = await self._run_bounded_loop(
                run,
                started=started,
                db=db,
                user_instructions=user_instructions,
                persona_fragment=persona_fragment,
                history=history,
                cancellation=cancellation,
                enable_thinking=enable_thinking,
                approval_id=approval_id,
            )
            run_span.set_attribute("status", result.status.value)
            if result.error_code is not None:
                run_span.set_attribute("error_code", result.error_code.value)
        self._record_run_metrics(
            run,
            result,
            duration=time.monotonic() - started,
            tokens_before=tokens_before,
            cost_before=cost_before,
        )
        return result

    @staticmethod
    def _input_token_bound(model: str, messages: list[dict[str, object]]) -> int:
        """按代码目录的最大上下文保守预留，未知或非文本计费不得推测上界。"""
        spec = model_registry_service.code_catalog(model)
        bound = spec.get("context_length") if spec else None
        if (
            type(bound) is not int
            or bound <= 0
            or any(
                message.get("content") is not None and not isinstance(message.get("content"), str)
                for message in messages
            )
        ):
            raise budget_service.BudgetExceededError(
                "input_bound_unknown", "模型输入计费上界不可验证"
            )
        return bound

    @staticmethod
    async def _record_runtime_denial(
        run: AgentRun,
        db: AsyncSession | None,
        kind: str,
        code: str,
    ) -> None:
        """运行硬限和策略拒绝共用持久证据入口，内存测试无需数据库。"""
        if db is not None:
            await flag_service.record_denial(
                db,
                kind=kind,
                user=await db.get(User, run.user_id),
                subject_type="run",
                subject_id=str(run.id),
                code=code,
            )

    async def _runtime_boundary(self, run: AgentRun, db: AsyncSession) -> CoordinatorResult | None:
        """每次模型或工具动作前重新检查暂停及模型熔断。"""
        user = await db.get(User, run.user_id)
        if user is None:
            return self._failure(run, AgentErrorCode.RUN_NOT_EXECUTABLE, "用户不存在")
        if await flag_service.agent_paused(db, user):
            await flag_service.record_denial(
                db,
                kind="kill_switch",
                user=user,
                subject_type="run",
                subject_id=str(run.id),
                code="AGENT_PAUSED",
            )
            return self._finish(run, AgentRunStatus.waiting_input, error_message="AGENT_PAUSED")
        try:
            await model_registry_service.check_model_available(db, run.model, user)
            await model_registry_service.check_region(db, run.model, self._effective_policy)
        except model_registry_service.ModelGovernanceError as error:
            await flag_service.record_denial(
                db,
                kind="kill_switch",
                user=user,
                subject_type="model",
                subject_id=run.model,
                code=error.code,
            )
            return self._finish(run, AgentRunStatus.waiting_input, error_message=error.code)
        return None

    def _pinned_policy_version(self) -> int | None:
        """取钉住策略里最具体层级的版本号；无策略返回 None。"""

        ids = self._effective_policy.source_version_ids if self._effective_policy else {}
        for scope in ("assistant", "user", "tenant", "platform"):
            if scope in ids:
                return ids[scope]
        return None

    def _record_run_metrics(
        self,
        run: AgentRun,
        result: CoordinatorResult,
        *,
        duration: float,
        tokens_before: tuple[int, int],
        cost_before: Decimal,
    ) -> None:
        """记录本次 Run 片段的终态、耗时、Step 数、token 与估算成本。

        token 与成本按**本次片段的增量**上报：审批暂停后恢复会在同一个 Run 上再调
        一次 ``run()``，直接上报累计值会把恢复前的用量重复计一遍。耗时与 Step 数
        只在 Run 真正进入终态时上报，避免把暂停片段计成一次完整 Run 的分布样本。
        """

        AGENT_RUNS_TOTAL.inc(status=result.status.value, model=run.model)
        input_delta = max(0, (run.input_tokens or 0) - tokens_before[0])
        output_delta = max(0, (run.output_tokens or 0) - tokens_before[1])
        if input_delta:
            AGENT_TOKENS_TOTAL.inc(input_delta, model=run.model, direction="input")
        if output_delta:
            AGENT_TOKENS_TOTAL.inc(output_delta, model=run.model, direction="output")
        cost_delta = (run.estimated_cost_cny or Decimal("0")) - cost_before
        if cost_delta > 0:
            AGENT_ESTIMATED_COST_USD.inc(
                cost_service.cny_to_usd_metrics(cost_delta), model=run.model
            )
        if result.status in TERMINAL_RUN_STATUSES:
            AGENT_RUN_DURATION_SECONDS.observe(duration)
            AGENT_STEPS_PER_RUN.observe(run.current_step or 0)

    async def _run_bounded_loop(
        self,
        run: AgentRun,
        *,
        started: float,
        db: AsyncSession | None = None,
        user_instructions: str = "",
        persona_fragment: str = "",
        history: Sequence[dict[str, object]] = (),
        cancellation: asyncio.Event | Callable[[], Awaitable[bool]] | None = None,
        enable_thinking: bool = False,
        approval_id: uuid.UUID | None = None,
    ) -> CoordinatorResult:
        """运行一次 bounded loop，并按需写回兼容的 assistant Message。"""

        if run.status in TERMINAL_RUN_STATUSES:
            return self._failure(run, AgentErrorCode.RUN_NOT_EXECUTABLE, "Run 已经结束")
        if await self._is_cancelled(cancellation):
            return self._finish(run, AgentRunStatus.cancelled, AgentErrorCode.AGENT_CANCELLED)

        max_steps = min(run.max_steps or DEFAULT_MAX_STEPS, HARD_MAX_STEPS)
        limits = (
            (self._effective_policy.rules.get("limits") or {}) if self._effective_policy else {}
        )
        if limits.get("max_steps") is not None:
            max_steps = min(max_steps, limits["max_steps"])
        if limits.get("max_duration_seconds") is not None:
            self._budget = CoordinatorBudget(
                self._budget.max_tokens,
                self._budget.max_cost_cny,
                min(
                    self._budget.max_duration_seconds or float("inf"),
                    limits["max_duration_seconds"],
                ),
            )
        if db is not None:
            boundary = await self._runtime_boundary(run, db)
            if boundary is not None:
                return boundary
        run.current_step = run.current_step or 0
        run.input_tokens = run.input_tokens or 0
        run.output_tokens = run.output_tokens or 0
        run.estimated_cost_usd = run.estimated_cost_usd or Decimal("0")
        run.estimated_cost_cny = run.estimated_cost_cny or Decimal("0")
        if max_steps <= 0:
            await self._record_runtime_denial(run, db, "budget_exceeded", "max_steps")
            return self._failure(run, AgentErrorCode.AGENT_STEP_LIMIT_EXCEEDED, "Step 预算已耗尽")
        run.status = AgentRunStatus.running
        # 上一次等待的原因在此前边界检查中已确认解除，新执行片段不保留过期错误。
        run.error_code = None
        run.error_message = None
        await self._emit(run, "run_started", {"model": run.model, "max_steps": max_steps})
        with self._tracer.start_as_current_span("memory.retrieve"):
            memory_context = await self._memory_context(run, db)
        knowledge_context = await self._knowledge_context(run, db)
        if knowledge_context:
            await self._emit(
                run,
                "knowledge_context_loaded",
                {
                    "citations": [
                        f"kb:{citation.document_id}:{citation.chunk_index}"
                        for citation in knowledge_context
                    ]
                },
            )
        with self._tracer.start_as_current_span(SPAN_CONTEXT_BUILD):
            messages = self._context_builder.build(
                goal=run.goal,
                user_instructions=user_instructions,
                persona_fragment=persona_fragment,
                history=history,
                memories=memory_context,
                knowledge=knowledge_context,
            )
        tools = [self._tool_definition(spec) for spec in self._tool_registry.list_specs()]
        content = ""
        thinking = ""
        recent_calls: list[tuple[str, str]] = []
        total_tokens = run.input_tokens + run.output_tokens
        tool_calls_summary: list[dict[str, object]] = []

        while True:
            if db is not None:
                boundary = await self._runtime_boundary(run, db)
                if boundary is not None:
                    return boundary
            if await self._is_cancelled(cancellation):
                return self._finish(run, AgentRunStatus.cancelled, AgentErrorCode.AGENT_CANCELLED)
            budget_error = self._budget_error(started, total_tokens, run.estimated_cost_cny)
            if budget_error is not None:
                await self._record_runtime_denial(run, db, "budget_exceeded", budget_error.value)
                return self._finish(
                    run, AgentRunStatus.waiting_budget, budget_error, "Agent 预算已耗尽"
                )
            if run.current_step >= max_steps:
                await self._record_runtime_denial(run, db, "budget_exceeded", "max_steps")
                return self._failure(
                    run, AgentErrorCode.AGENT_STEP_LIMIT_EXCEEDED, "Step 预算已耗尽"
                )

            output_limit: int | None = None
            if db is not None and self._enforce_budget:
                user = await db.get(User, run.user_id)
                if user is None:
                    return self._failure(run, AgentErrorCode.RUN_NOT_EXECUTABLE, "用户不存在")
                try:
                    output_limit = await budget_service.reserve_model_call(
                        db,
                        user,
                        run,
                        input_bound=self._input_token_bound(run.model, messages),
                        policy=self._effective_policy,
                        max_tokens=self._budget.max_tokens,
                        max_cost_cny=self._budget.max_cost_cny,
                    )
                except budget_service.BudgetExceededError as error:
                    if error.scope == "run_not_executable":
                        return CoordinatorResult(
                            status=run.status, error_code=AgentErrorCode.RUN_NOT_EXECUTABLE
                        )
                    await self._record_runtime_denial(run, db, "budget_exceeded", error.scope)
                    return self._finish(
                        run,
                        AgentRunStatus.waiting_budget,
                        AgentErrorCode.AGENT_COST_BUDGET_EXCEEDED,
                        str(error),
                    )
            self._reserved_call = output_limit is not None
            run.current_step += 1
            self._add_step(run, AgentStepKind.model, {"message_count": len(messages)})
            await self._emit(run, "step_started", {"sequence": run.current_step, "kind": "model"})
            try:
                with self._tracer.start_as_current_span(
                    SPAN_MODEL_CALL, attributes={"model": run.model}
                ):
                    events = await self._collect_model_events(
                        run.model,
                        messages,
                        tools,
                        cancellation=cancellation,
                        enable_thinking=enable_thinking,
                        max_output_tokens=output_limit,
                        remaining_duration=self._remaining_duration(started),
                    )
            except AgentCoordinatorError as error:
                return self._finish(run, AgentRunStatus.cancelled, error.code, error.message)
            self._end_step(
                run,
                AgentStepStatus.failed
                if any(isinstance(event, ModelFailed) for event in events)
                else AgentStepStatus.succeeded,
            )
            usages = [event for event in events if isinstance(event, UsageDelta)]
            if db is not None and self._reserved_call:
                assert user is not None
                try:
                    if len(usages) != 1 or any(
                        isinstance(event, ModelFailed) and event.code == "MODEL_EVENT_MALFORMED"
                        for event in events
                    ):
                        raise budget_service.BudgetExceededError(
                            "usage_unconfirmed", "供应商用量缺失或重复"
                        )
                    usage = usages[0]
                    if (
                        any(
                            type(value) is not int or value < 0
                            for value in (
                                usage.input_tokens,
                                usage.output_tokens,
                                usage.total_tokens,
                            )
                        )
                        or usage.total_tokens != usage.input_tokens + usage.output_tokens
                    ):
                        raise budget_service.BudgetExceededError(
                            "usage_unconfirmed", "供应商用量不一致"
                        )
                    await budget_service.settle_model_call(
                        db,
                        user,
                        run,
                        input_tokens=usage.input_tokens,
                        output_tokens=usage.output_tokens,
                        cached_input_tokens=usage.cached_input_tokens,
                        reasoning_tokens=usage.reasoning_tokens,
                    )
                except budget_service.BudgetExceededError as error:
                    await self._record_runtime_denial(run, db, "budget_exceeded", error.scope)
                    return self._finish(
                        run,
                        AgentRunStatus.waiting_budget,
                        AgentErrorCode.AGENT_COST_BUDGET_EXCEEDED,
                        str(error),
                    )
            if not events:
                return self._failure(run, AgentErrorCode.MODEL_FAILED, "模型未返回事件")
            pending: dict[str, _PendingToolCall] = {}
            round_content = ""
            round_thinking = ""
            round_tokens = 0
            round_input = 0
            round_output = 0
            model_failure: ModelFailed | None = None
            for event in events:
                if isinstance(event, ContentDelta):
                    round_content += event.token
                elif event.__class__.__name__ == "ThinkingDelta":
                    round_thinking += getattr(event, "token", "")
                elif isinstance(event, UsageDelta):
                    round_tokens += event.total_tokens
                    round_input += event.input_tokens
                    round_output += event.output_tokens
                    if not self._reserved_call:
                        run.input_tokens += event.input_tokens
                        run.output_tokens += event.output_tokens
                elif isinstance(event, ToolCallStart):
                    pending[event.tool_call_id] = _PendingToolCall(event.tool_call_id, event.name)
                elif isinstance(event, ToolCallArgumentsDelta):
                    call = pending.get(event.tool_call_id)
                    if call is None:
                        return self._failure(
                            run,
                            AgentErrorCode.INVALID_TOOL_CALL,
                            "工具调用缺少开始事件",
                        )
                    call.arguments += event.args_chunk
                elif isinstance(event, ToolCallEnd):
                    call = pending.get(event.tool_call_id)
                    if call is not None:
                        call.ended = True
                elif isinstance(event, ModelFailed):
                    model_failure = event
            total_tokens += round_tokens
            if not self._reserved_call:
                run.estimated_cost_cny = (
                    run.estimated_cost_cny or Decimal("0")
                ) + cost_service.estimate_cny(self._prices, round_input, round_output)
            budget_error = self._budget_error(started, total_tokens, run.estimated_cost_cny)
            if budget_error is not None:
                await self._record_runtime_denial(run, db, "budget_exceeded", budget_error.value)
                return self._finish(
                    run, AgentRunStatus.waiting_budget, budget_error, "Agent 预算已耗尽"
                )
            if model_failure is not None:
                return self._failure(
                    run, self._model_error_code(model_failure.code), model_failure.message
                )
            if round_content:
                content += round_content
            if round_thinking:
                thinking += round_thinking

            if not pending:
                await self._write_message(run, content, thinking, tool_calls_summary, db)
                await self._emit(
                    run,
                    "run_completed",
                    {"status": AgentRunStatus.succeeded.value, "content": content},
                )
                return self._finish(run, AgentRunStatus.succeeded, content=content)

            messages.append(
                {
                    "role": "assistant",
                    "content": round_content or None,
                    "tool_calls": [
                        {
                            "id": call.tool_call_id,
                            "type": "function",
                            "function": {
                                "name": call.name,
                                "arguments": call.arguments,
                            },
                        }
                        for call in pending.values()
                    ],
                }
            )
            for call in pending.values():
                budget_error = self._budget_error(started, total_tokens, run.estimated_cost_cny)
                if budget_error is not None:
                    await self._record_runtime_denial(
                        run, db, "budget_exceeded", budget_error.value
                    )
                    return self._finish(
                        run, AgentRunStatus.waiting_budget, budget_error, "Agent 预算已耗尽"
                    )
                if db is not None:
                    boundary = await self._runtime_boundary(run, db)
                    if boundary is not None:
                        return boundary
                try:
                    arguments = json.loads(call.arguments)
                except (TypeError, ValueError, json.JSONDecodeError) as error:
                    return self._failure(
                        run, AgentErrorCode.INVALID_TOOL_CALL, "工具参数不是有效 JSON", error
                    )
                if not isinstance(arguments, dict):
                    return self._failure(
                        run,
                        AgentErrorCode.INVALID_TOOL_CALL,
                        "工具参数必须是对象",
                    )
                signature = (
                    call.name,
                    json.dumps(arguments, sort_keys=True, separators=(",", ":")),
                )
                recent_calls.append(signature)
                if len(recent_calls) >= 3 and recent_calls[-3:] == [signature] * 3:
                    return self._failure(
                        run, AgentErrorCode.AGENT_LOOP_DETECTED, "检测到重复工具调用"
                    )
                if run.current_step >= max_steps:
                    await self._record_runtime_denial(run, db, "budget_exceeded", "max_steps")
                    return self._failure(
                        run, AgentErrorCode.AGENT_STEP_LIMIT_EXCEEDED, "Step 预算已耗尽"
                    )
                try:
                    spec = self._tool_registry.get_spec(call.name)
                except ToolRegistrationError as error:
                    return self._failure(run, AgentErrorCode.TOOL_FAILED, error.code.value, error)
                execution_location = (
                    "cloud" if spec.execution_location == "either" else spec.execution_location
                )
                execution: ToolExecution | None = None
                if db is not None:
                    if approval_id is not None:
                        approval_request = await db.scalar(
                            select(ApprovalRequest).where(
                                ApprovalRequest.id == approval_id,
                                ApprovalRequest.run_id == run.id,
                                ApprovalRequest.user_id == run.user_id,
                            )
                        )
                        if approval_request is not None:
                            execution = await db.scalar(
                                select(ToolExecution)
                                .where(
                                    ToolExecution.run_id == run.id,
                                    ToolExecution.step_id == approval_request.step_id,
                                    ToolExecution.tool_name == call.name,
                                    ToolExecution.status == ToolExecutionStatus.waiting,
                                )
                                .order_by(ToolExecution.created_at.desc())
                            )
                    try:
                        if execution is None:
                            desktop_node_id: uuid.UUID | None = None
                            if execution_location == "desktop":
                                desktop_node = await select_fresh_node(
                                    user_id=run.user_id, tool_name=call.name, db=db
                                )
                                if desktop_node is None:
                                    return self._failure(
                                        run,
                                        AgentErrorCode.TOOL_FAILED,
                                        "EXECUTION_NODE_REQUIRED",
                                    )
                                desktop_node_id = desktop_node.id
                            execution = await self._tool_runtime.create_execution(
                                user_id=run.user_id,
                                tenant_id=run.tenant_id,
                                tool_name=call.name,
                                arguments=arguments,
                                execution_location=execution_location,
                                db=db,
                                run_id=run.id,
                                step_id=run.steps[-1].id,
                                node_id=desktop_node_id,
                                policy_version_id=self._pinned_policy_version(),
                            )
                    except ToolBudgetExceededError as error:
                        return self._finish(
                            run,
                            AgentRunStatus.waiting_budget,
                            AgentErrorCode.AGENT_COST_BUDGET_EXCEEDED,
                            error.scope,
                        )
                    except ToolRuntimeError as error:
                        return self._failure(
                            run,
                            AgentErrorCode.TOOL_KILLED
                            if str(error) == "TOOL_KILLED"
                            else AgentErrorCode.TOOL_FAILED,
                            str(error),
                            error,
                        )
                with self._tracer.start_as_current_span(
                    SPAN_POLICY_EVALUATE, attributes={"tool": call.name}
                ):
                    if self._effective_policy is not None:
                        allowed, deny_code = governance_policy.tool_decision(
                            spec, self._effective_policy, arguments, execution_location
                        )
                        if not allowed:
                            decision = PolicyDecision(False, deny_code or "TOOL_DENIED")
                        else:
                            decision = self._policy.decide(spec)
                    else:
                        decision = self._policy.decide(spec)
                if not decision.allowed:
                    if decision.reason != "TOOL_APPROVAL_REQUIRED":
                        if db is not None:
                            await flag_service.record_denial(
                                db,
                                kind="policy_denied",
                                user=await db.get(User, run.user_id),
                                subject_type="tool",
                                subject_id=call.name,
                                code=decision.reason or "TOOL_DENIED",
                            )
                        return self._failure(
                            run, AgentErrorCode.TOOL_FAILED, decision.reason or "TOOL_DENIED"
                        )
                    if approval_id is None:
                        with self._tracer.start_as_current_span(
                            "approval.request",
                            attributes={"tool": call.name, "status": "waiting"},
                        ) as approval_span:
                            approval_step = AgentStep(
                                id=uuid.uuid4(),
                                run_id=run.id,
                                sequence=run.current_step + 1,
                                kind=AgentStepKind.approval,
                                status=AgentStepStatus.waiting,
                                input_json={
                                    "name": call.name,
                                    "execution_location": execution_location,
                                },
                            )
                            run.current_step += 1
                            run.steps.append(approval_step)
                            approval_request = await self._approval_service.create_request(
                                run=run,
                                step=approval_step,
                                tool_name=call.name,
                                arguments=arguments,
                                risk_level=self._approval_risk(spec.risk_level),
                                execution_location=execution_location,
                                action_summary=f"执行工具 {call.name}",
                                db=db,
                            )
                            approval_span.set_attribute("approval_id", str(approval_request.id))
                            if execution is not None and db is not None:
                                execution.step_id = approval_step.id
                                execution.status = ToolExecutionStatus.waiting
                                execution.error_code = AgentErrorCode.TOOL_APPROVAL_REQUIRED.value
                                execution.error_message = "工具执行需要审批"
                                await db.flush()
                            run.status = AgentRunStatus.waiting_approval
                            run.error_code = None
                            run.error_message = None
                            await self._emit(
                                run,
                                "approval_required",
                                {
                                    "tool_name": call.name,
                                    "execution_location": execution_location,
                                },
                            )
                            return CoordinatorResult(
                                status=AgentRunStatus.waiting_approval,
                                error_code=AgentErrorCode.TOOL_APPROVAL_REQUIRED,
                                error_message="工具执行需要审批",
                            )
                    try:
                        await self._approval_service.authorize_execution(
                            approval_id,
                            user_id=run.user_id,
                            tool_name=call.name,
                            arguments=arguments,
                            execution_location=execution_location,
                            db=db,
                        )
                    except ApprovalPayloadMismatchError as error:
                        return self._failure(
                            run, AgentErrorCode.APPROVAL_PAYLOAD_MISMATCH, str(error), error
                        )
                    except ApprovalError as error:
                        return self._failure(run, AgentErrorCode.APPROVAL_DENIED, str(error), error)
                run.current_step += 1
                self._add_step(run, AgentStepKind.tool, {"name": call.name, "arguments": arguments})
                desktop_dispatch: ToolExecution | None = None
                output: dict[str, object] | list[object] = {}
                if execution is not None and db is not None:
                    # 执行记录绑定实际工具步骤，诊断重试才能核验同一动作。
                    await db.flush()
                    execution.step_id = run.steps[-1].id
                    execution.idempotency_key = (
                        execution.idempotency_key or f"agent-step:{execution.step_id}"
                    )
                    if execution_location == "desktop":
                        # 桌面执行保持 queued，由网关投递给节点；本地不得代为执行。
                        desktop_dispatch = execution
                    else:
                        try:
                            await self._tool_runtime.start_execution(execution, db=db)
                        except ToolBudgetExceededError as error:
                            return self._finish(
                                run,
                                AgentRunStatus.waiting_budget,
                                AgentErrorCode.AGENT_COST_BUDGET_EXCEEDED,
                                error.scope,
                            )
                        except ToolRuntimeError as error:
                            return self._failure(
                                run,
                                AgentErrorCode.TOOL_KILLED
                                if str(error) == "TOOL_KILLED"
                                else AgentErrorCode.TOOL_FAILED,
                                str(error),
                                error,
                            )
                await self._emit(
                    run,
                    "step_started",
                    {"sequence": run.current_step, "kind": "tool", "name": call.name},
                )
                if desktop_dispatch is not None and db is not None:
                    remaining = self._remaining_duration(started)
                    timeout = min(self._tool_timeout_seconds, float(spec.timeout_seconds))
                    if remaining is not None:
                        timeout = min(timeout, remaining)
                    desktop_result = await self._await_desktop_execution(
                        desktop_dispatch, timeout_seconds=timeout, db=db
                    )
                    if isinstance(desktop_result, CoordinatorResult):
                        AGENT_TOOL_CALLS_TOTAL.inc(tool=call.name, status="failed")
                        return self._finish(
                            run,
                            desktop_result.status,
                            desktop_result.error_code,
                            desktop_result.error_message,
                        )
                    output = desktop_result
                else:
                    try:
                        remaining = self._remaining_duration(started)
                        timeout = min(self._tool_timeout_seconds, float(spec.timeout_seconds))
                        if remaining is not None:
                            timeout = min(timeout, remaining)
                        with self._tracer.start_as_current_span(
                            SPAN_TOOL_EXECUTE, attributes={"tool": call.name}
                        ):
                            output = await asyncio.wait_for(
                                self._tool_registry.execute(
                                    call.name,
                                    arguments,
                                    context=ToolContext(
                                        user_id=run.user_id,
                                        db=db,
                                        allowed_domains=self._effective_policy.rules.get(
                                            "allowed_domains"
                                        )
                                        if self._effective_policy
                                        else None,
                                    ),
                                ),
                                timeout=timeout,
                            )
                    except TimeoutError as error:
                        if execution is not None and db is not None:
                            await self._tool_runtime.fail_execution(
                                execution,
                                code=AgentErrorCode.TOOL_TIMEOUT.value,
                                message="工具执行超时",
                                db=db,
                            )
                        AGENT_TOOL_CALLS_TOTAL.inc(tool=call.name, status="timeout")
                        return self._failure(
                            run, AgentErrorCode.TOOL_TIMEOUT, "工具执行超时", error
                        )
                    except ToolError as error:
                        if execution is not None and db is not None:
                            await self._tool_runtime.fail_execution(
                                execution, code=error.code.value, message=str(error), db=db
                            )
                        code = (
                            AgentErrorCode.TOOL_TIMEOUT
                            if error.code is ToolErrorCode.TIMEOUT
                            else AgentErrorCode.TOOL_FAILED
                        )
                        AGENT_TOOL_CALLS_TOTAL.inc(
                            tool=call.name,
                            status="timeout" if code is AgentErrorCode.TOOL_TIMEOUT else "failed",
                        )
                        return self._failure(run, code, error.code.value, error)
                    if execution is not None and db is not None:
                        await self._tool_runtime.complete_success(execution, output=output, db=db)
                        if execution.artifact_ids and execution.result_json is not None:
                            output = execution.result_json
                self._end_step(run, AgentStepStatus.succeeded)
                if db is not None:
                    await db.commit()
                output_text = json.dumps(output, ensure_ascii=False, separators=(",", ":"))
                tool_calls_summary.append(
                    {"name": call.name, "arguments": arguments, "output": output}
                )
                AGENT_TOOL_CALLS_TOTAL.inc(tool=call.name, status="succeeded")
                await self._emit(
                    run,
                    "tool_completed",
                    {"name": call.name, "status": "succeeded"},
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.tool_call_id,
                        "name": call.name,
                        "content": output_text,
                    }
                )

    async def _memory_context(
        self, run: AgentRun, db: AsyncSession | None
    ) -> list[MemoryContextItem]:
        """读取当前租户和助理可用的 active 记忆；没有数据库时保持兼容。"""

        if db is None:
            return []
        # goal 是任务描述（上限 20000 字）而不是检索式，必须按检索查询的上限裁剪后再用：
        # 整段下发会被工具契约判为非法参数，最终对用户显示成「本地记忆不可用」。
        # 裁剪几乎不损失召回 —— 云端 FTS 在 2046 字节处就已经退化成空查询。
        query = run.goal[:MEMORY_SEARCH_MAX_QUERY_CHARS]
        try:
            outcome = await search_active_memories(
                user_id=run.user_id,
                assistant_id=run.assistant_id,
                query=query,
                query_embedding=await maybe_embed_text(query),
                db=db,
                limit=8,
            )
        except SQLAlchemyError:
            return []
        return to_context_items(outcome.results)

    async def _knowledge_context(
        self, run: AgentRun, db: AsyncSession | None
    ) -> list[KnowledgeCitation]:
        """读取当前用户可访问的已发布资料，不可用时保持 Agent Run 可执行。"""

        if db is None:
            return []
        try:
            return await search_accessible_knowledge(
                user_id=run.user_id,
                query=run.goal,
                db=db,
                limit=6,
            )
        except SQLAlchemyError:
            return []

    async def _emit(self, run: AgentRun, event_type: str, payload: dict[str, object]) -> None:
        """通过可选 EventStore 持久化脱敏的运行事件。"""

        step_id = run.steps[-1].id if run.steps else None
        self._metrics.emit(
            event_type,
            run_id=run.id,
            step_id=step_id,
            user_id=run.user_id,
        )

        if self._event_store is not None:
            await self._event_store.append(
                run.id,
                event_type,
                payload,
                tenant_id=run.user_id,
            )

    async def _collect_model_events(
        self,
        model: str,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]],
        *,
        cancellation: asyncio.Event | Callable[[], Awaitable[bool]] | None,
        enable_thinking: bool,
        max_output_tokens: int | None = None,
        remaining_duration: float | None = None,
    ) -> list[ModelEvent]:
        """在 60 秒单次调用边界内收集一轮模型事件。"""

        for attempt in range((0 if max_output_tokens is not None else self._max_model_retries) + 1):
            if await self._is_cancelled(cancellation):
                raise AgentCoordinatorError(AgentErrorCode.AGENT_CANCELLED)
            events: list[ModelEvent] = []
            try:
                timeout = (
                    min(self._model_timeout_seconds, remaining_duration)
                    if remaining_duration is not None
                    else self._model_timeout_seconds
                )
                async with asyncio.timeout(timeout):
                    stream = (
                        self._model_stream(model, messages, tools, enable_thinking=enable_thinking)
                        if max_output_tokens is None
                        else self._model_stream(
                            model,
                            messages,
                            tools,
                            enable_thinking=enable_thinking,
                            max_output_tokens=max_output_tokens,
                        )
                    )
                    async for event in stream:
                        events.append(event)
            except TimeoutError:
                if max_output_tokens is None and attempt < self._max_model_retries and not events:
                    continue
                return [*events, ModelFailed(code="MODEL_TIMEOUT", message="模型调用超时")]
            except (OSError, RuntimeError, TypeError, ValueError):
                if max_output_tokens is None and attempt < self._max_model_retries and not events:
                    continue
                return [*events, ModelFailed(code="MODEL_PROVIDER_ERROR", message="模型调用失败")]
            if (
                events
                and isinstance(events[-1], ModelFailed)
                and max_output_tokens is None
                and events[-1].retryable
                and attempt < self._max_model_retries
            ):
                continue
            return events
        return [ModelFailed(code="MODEL_PROVIDER_ERROR", message="模型调用失败")]

    @staticmethod
    def _tool_definition(spec: ToolSpec) -> dict[str, object]:
        """将 ToolSpec 转为 provider-neutral function 定义。"""

        return {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.input_schema,
            },
        }

    @staticmethod
    def _approval_risk(risk: ToolRisk) -> ApprovalRiskLevel:
        """将工具风险归一为审批模型可持久化的等级。"""
        value = risk.value
        if value in {ToolRisk.read.value, ToolRisk.low.value}:
            return ApprovalRiskLevel.low
        if value in {ToolRisk.local_write.value, ToolRisk.reversible_write.value}:
            return ApprovalRiskLevel.medium
        if value == ToolRisk.external_side_effect.value:
            return ApprovalRiskLevel.high
        return ApprovalRiskLevel.critical

    @staticmethod
    def _add_step(run: AgentRun, kind: AgentStepKind, input_json: dict[str, object]) -> None:
        """将单步记录挂到 Run，供 worker 或调用方持久化。"""

        run.steps.append(
            AgentStep(
                run_id=run.id,
                sequence=run.current_step,
                kind=kind,
                status=AgentStepStatus.running,
                started_at=datetime.now(UTC),
                input_json=input_json,
            )
        )

    @staticmethod
    def _end_step(run: AgentRun, status: AgentStepStatus) -> None:
        """结束当前执行步骤并保存活动时长，审批和预算等待不占执行用时。"""
        if run.steps and run.steps[-1].status is AgentStepStatus.running:
            run.steps[-1].finished_at = datetime.now(UTC)
            run.steps[-1].status = status

    async def _write_message(
        self,
        run: AgentRun,
        content: str,
        thinking: str,
        tool_calls: list[dict[str, object]],
        db: AsyncSession | None,
    ) -> None:
        """仅当 Run 绑定会话时写回现有 assistant Message。"""

        if db is None or run.conversation_id is None:
            return
        conversation = await db.get(Conversation, run.conversation_id)
        if conversation is None or conversation.user_id != run.user_id:
            raise AgentCoordinatorError(AgentErrorCode.RUN_NOT_EXECUTABLE, "会话归属不匹配")
        message = Message(
            conv_id=conversation.id,
            role=MessageRole.assistant,
            content=content,
            thinking_content=thinking or None,
            tool_calls=tool_calls or None,
            model=run.model,
            tokens_used=run.input_tokens + run.output_tokens,
        )
        db.add(message)
        conversation.last_message_at = message.created_at
        await db.flush()

    def _budget_error(
        self, started: float, total_tokens: int, cost: Decimal
    ) -> AgentErrorCode | None:
        """返回当前首个耗尽的预算错误码。"""

        if self._budget.max_tokens is not None and total_tokens >= self._budget.max_tokens:
            return AgentErrorCode.AGENT_TOKEN_BUDGET_EXCEEDED
        if self._budget.max_cost_cny is not None and cost >= self._budget.max_cost_cny:
            return AgentErrorCode.AGENT_COST_BUDGET_EXCEEDED
        if (
            self._budget.max_duration_seconds is not None
            and self._elapsed_before + time.monotonic() - started
            >= self._budget.max_duration_seconds
        ):
            return AgentErrorCode.AGENT_TIME_BUDGET_EXCEEDED
        return None

    def _remaining_duration(self, started: float) -> float | None:
        """返回本次 Run 的剩余墙钟预算。"""

        if self._budget.max_duration_seconds is None:
            return None
        return max(
            0.0,
            self._budget.max_duration_seconds - self._elapsed_before - (time.monotonic() - started),
        )

    @staticmethod
    async def _is_cancelled(
        cancellation: asyncio.Event | Callable[[], Awaitable[bool]] | None,
    ) -> bool:
        """兼容 Event 和 Worker cancellation token 风格的取消检查。"""

        if cancellation is None:
            return False
        if isinstance(cancellation, asyncio.Event):
            return cancellation.is_set()
        return await cancellation()

    async def _await_desktop_execution(
        self, execution: ToolExecution, *, timeout_seconds: float, db: AsyncSession
    ) -> dict[str, object] | CoordinatorResult:
        """等待桌面节点回写终态；超时按工具超时失败，结果取统一结果的 data。

        执行记录由本会话写入，必须先提交，网关扫描才能看见并投递给节点。
        """

        if timeout_seconds <= 0:
            await flag_service.record_denial(
                db,
                kind="budget_exceeded",
                user=await db.get(User, execution.user_id),
                subject_type="tool",
                subject_id=execution.tool_name,
                code=AgentErrorCode.AGENT_TIME_BUDGET_EXCEEDED.value,
            )
            await self._tool_runtime.fail_execution(
                execution,
                code=AgentErrorCode.AGENT_TIME_BUDGET_EXCEEDED.value,
                message="桌面投递前活动时长已耗尽",
                db=db,
            )
            return CoordinatorResult(
                status=AgentRunStatus.waiting_budget,
                error_code=AgentErrorCode.AGENT_TIME_BUDGET_EXCEEDED,
                error_message="桌面投递前活动时长已耗尽",
            )
        await db.commit()
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            await db.refresh(execution)
            if execution.status is ToolExecutionStatus.succeeded:
                result = execution.result_json if isinstance(execution.result_json, dict) else {}
                data = result.get("data")
                if isinstance(data, dict):
                    return data
                summary = result.get("summary")
                return {"summary": summary} if isinstance(summary, str) else {}
            if execution.status in {
                ToolExecutionStatus.failed,
                ToolExecutionStatus.cancelled,
            }:
                return CoordinatorResult(
                    status=AgentRunStatus.failed,
                    error_code=AgentErrorCode.TOOL_FAILED,
                    error_message=execution.error_message or execution.error_code or "工具执行失败",
                )
            await asyncio.sleep(0.5)
        await self._tool_runtime.fail_execution(
            execution,
            code=AgentErrorCode.TOOL_TIMEOUT.value,
            message="桌面节点执行超时",
            db=db,
        )
        await db.commit()
        return CoordinatorResult(
            status=AgentRunStatus.failed,
            error_code=AgentErrorCode.TOOL_TIMEOUT,
            error_message="桌面节点执行超时",
        )

    @staticmethod
    def _model_error_code(code: str) -> AgentErrorCode:
        """把 ai_service 的终态错误归一为 coordinator 错误码。"""

        if code == "MODEL_TIMEOUT":
            return AgentErrorCode.MODEL_TIMEOUT
        return AgentErrorCode.MODEL_FAILED

    @staticmethod
    def _finish(
        run: AgentRun,
        status: AgentRunStatus,
        error_code: AgentErrorCode | None = None,
        error_message: str | None = None,
        *,
        content: str = "",
    ) -> CoordinatorResult:
        """更新 Run 终态并返回稳定结果。"""

        AgentCoordinator._end_step(
            run,
            AgentStepStatus.succeeded
            if status is AgentRunStatus.succeeded
            else AgentStepStatus.failed,
        )
        run.status = status
        run.error_code = error_code.value if error_code else None
        run.error_message = error_message
        return CoordinatorResult(
            status=status,
            content=content,
            error_code=error_code,
            error_message=error_message,
        )

    @classmethod
    def _failure(
        cls,
        run: AgentRun,
        code: AgentErrorCode,
        message: str,
        cause: BaseException | None = None,
    ) -> CoordinatorResult:
        """统一处理可预测失败；保留 cause 仅用于异常链。"""

        del cause
        result = cls._finish(run, AgentRunStatus.failed, code, message)
        return result
