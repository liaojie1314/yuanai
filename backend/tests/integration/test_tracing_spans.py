"""OTel span 树与队列跨进程上下文传播集成测试。

TracerProvider 由测试注入（InMemorySpanExporter），不依赖 Collector；
断言 agent.run → model.call / tool.execute 的父子结构，以及
span attributes 只含白名单键（无 prompt / token 等敏感键）。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.models.agent_run import AgentRun, AgentRunStatus
from app.observability.redaction import ALLOWED_SPAN_ATTRIBUTE_KEYS
from app.observability.tracing import (
    SPAN_AGENT_RUN,
    SPAN_MODEL_CALL,
    SPAN_TOOL_EXECUTE,
    RedactingSpanProcessor,
    current_trace_context,
    extract_queue_context,
)
from app.services.agent.coordinator import AgentCoordinator
from app.services.agent.queue import AgentQueue, QueueItem
from app.services.ai_service import (
    ContentDelta,
    ModelCompleted,
    ModelEvent,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallStart,
)
from app.tools.contracts import ToolRisk, ToolSpec
from app.tools.registry import ToolRegistry


@dataclass
class ModelScript:
    """按模型轮次返回 provider-neutral 事件。"""

    rounds: list[list[ModelEvent]]

    def __post_init__(self) -> None:
        self.calls: list[list[dict[str, object]]] = []

    async def __call__(
        self,
        _model: str,
        messages: list[dict[str, object]],
        _tools: list[dict[str, object]],
        *,
        enable_thinking: bool = False,
    ) -> AsyncGenerator[ModelEvent, None]:
        del enable_thinking
        self.calls.append([dict(message) for message in messages])
        events = self.rounds.pop(0)
        for event in events:
            yield event


def _tool_registry() -> ToolRegistry:
    """构造一个测试用的无副作用工具注册表。"""

    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="echo",
            description="返回输入文本",
            input_schema={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
            risk_level=ToolRisk.read,
            execution_location="cloud",
            timeout_seconds=30,
        ),
        lambda args, _context: {"echo": args["text"]},
    )
    return registry


def _tool_round(text: str = "one") -> list[ModelEvent]:
    """生成一个完整的单工具调用轮次。"""

    return [
        ToolCallStart(tool_call_id="call-1", name="echo"),
        ToolCallArgumentsDelta(tool_call_id="call-1", args_chunk=json.dumps({"text": text})),
        ToolCallEnd(tool_call_id="call-1"),
        ModelCompleted(finish_reason="tool_calls"),
    ]


def _new_run() -> AgentRun:
    """构造一个未落库的 Run 对象（coordinator 接受内存对象）。"""

    return AgentRun(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        assistant_id=uuid.uuid4(),
        goal="做任务",
        model="agnes-2.5-flash",
        status=AgentRunStatus.queued,
    )


def _provider_with_capture() -> tuple[TracerProvider, InMemorySpanExporter]:
    """TracerProvider + InMemory 导出器，中间包一层白名单脱敏 processor。"""

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(RedactingSpanProcessor(SimpleSpanProcessor(exporter)))
    return provider, exporter


async def test_run_span_tree_contains_model_and_tool_children() -> None:
    """run() 产生 agent.run 根 span，每轮 model.call 与每次 tool.execute 都是其子 span。"""

    provider, exporter = _provider_with_capture()
    tracer = provider.get_tracer("test")
    model = ModelScript(
        [
            _tool_round("one"),
            [ContentDelta(token="答案"), ModelCompleted()],
        ]
    )
    coordinator = AgentCoordinator(
        model_stream=model, tool_registry=_tool_registry(), tracer=tracer
    )
    run = _new_run()

    result = await coordinator.run(run)

    assert result.status is AgentRunStatus.succeeded
    spans = exporter.get_finished_spans()
    names = [span.name for span in spans]
    assert SPAN_AGENT_RUN in names
    # 两轮模型调用 → 两个 model.call；一次工具执行 → 一个 tool.execute
    model_spans = [span for span in spans if span.name == SPAN_MODEL_CALL]
    tool_spans = [span for span in spans if span.name == SPAN_TOOL_EXECUTE]
    assert len(model_spans) == 2
    assert len(tool_spans) == 1

    agent_run_span = next(span for span in spans if span.name == SPAN_AGENT_RUN)
    root_id = agent_run_span.context.span_id
    for child in (*model_spans, *tool_spans):
        assert child.context.trace_id == agent_run_span.context.trace_id
        assert child.parent is not None
        assert child.parent.span_id == root_id


async def test_run_span_attributes_stay_whitelisted() -> None:
    """所有 span 的 attributes 只含白名单键；agent.run 带 run_id/model/tenant_id/status。"""

    provider, exporter = _provider_with_capture()
    tracer = provider.get_tracer("test")
    model = ModelScript([[ContentDelta(token="最终答案"), ModelCompleted()]])
    coordinator = AgentCoordinator(
        model_stream=model, tool_registry=_tool_registry(), tracer=tracer
    )
    run = _new_run()

    await coordinator.run(run)

    spans = exporter.get_finished_spans()
    assert spans
    for span in spans:
        attrs = dict(span.attributes or {})
        assert not ({"prompt", "token", "content"} & attrs.keys())
        assert set(attrs) <= ALLOWED_SPAN_ATTRIBUTE_KEYS

    agent_run_span = next(span for span in spans if span.name == SPAN_AGENT_RUN)
    attrs = dict(agent_run_span.attributes or {})
    assert attrs["run_id"] == str(run.id)
    assert attrs["model"] == "agnes-2.5-flash"
    assert attrs["tenant_id"] == str(run.tenant_id)
    assert attrs["status"] == "succeeded"


async def test_redacting_processor_drops_sensitive_keys_from_spans() -> None:
    """span 创建时塞入敏感键，导出前已被白名单 processor 丢弃。"""

    provider, exporter = _provider_with_capture()
    tracer = provider.get_tracer("test")

    with tracer.start_as_current_span(
        SPAN_AGENT_RUN,
        attributes={"run_id": "run-1", "prompt": "原始提问", "token": "sk-secret"},
    ):
        pass

    (span,) = exporter.get_finished_spans()
    assert dict(span.attributes or {}) == {"run_id": "run-1"}


def test_queue_item_without_trace_context_decodes_from_legacy_payload() -> None:
    """旧负载没有 trace_context 字段时反序列化不崩，值为 None。"""

    payload = json.dumps({"tenant_id": str(uuid.uuid4()), "run_id": str(uuid.uuid4())})

    item = AgentQueue._decode_item(payload)

    assert item.trace_context is None


def test_queue_item_roundtrip_preserves_trace_context() -> None:
    """新增字段在编解码后保持不变。"""

    item = QueueItem(
        tenant_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        trace_context="00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01",
    )

    decoded = AgentQueue._decode_item(AgentQueue._encode_item(item))

    assert decoded == item


async def test_enqueue_captures_current_traceparent_and_roundtrips() -> None:
    """enqueue 把当前 span 的 traceparent 写进队列项，dequeue 后可恢复同一条 trace。"""

    class FakeRedis:
        """只实现 enqueue/dequeue 用到的最小 Redis 接口。"""

        def __init__(self) -> None:
            self.lists: dict[str, list[str]] = {}
            self.sets: dict[str, set[str]] = {}

        async def sadd(self, key: str, value: str) -> int:
            members = self.sets.setdefault(key, set())
            if value in members:
                return 0
            members.add(value)
            return 1

        async def srem(self, key: str, value: str) -> int:
            members = self.sets.get(key)
            if members is not None and value in members:
                members.discard(value)
                return 1
            return 0

        async def rpush(self, key: str, value: str) -> int:
            self.lists.setdefault(key, []).append(value)
            return len(self.lists[key])

        async def rpoplpush(self, source: str, destination: str) -> str | None:
            values = self.lists.get(source)
            if not values:
                return None
            value = values.pop()
            self.lists.setdefault(destination, []).insert(0, value)
            return value

    provider, exporter = _provider_with_capture()
    tracer = provider.get_tracer("test")
    queue = AgentQueue(FakeRedis())

    with tracer.start_as_current_span(SPAN_AGENT_RUN, attributes={"run_id": "run-1"}):
        added = await queue.enqueue(uuid.uuid4(), uuid.uuid4())
    assert added is True

    item = await queue.dequeue()
    assert item is not None
    assert item.trace_context is not None and item.trace_context.startswith("00-")

    # worker 侧续链：恢复出的上下文与入队 span 同属一条 trace
    context = extract_queue_context(item.trace_context)
    attached = otel_context.attach(context)
    try:
        with tracer.start_as_current_span(SPAN_MODEL_CALL):
            pass
    finally:
        otel_context.detach(attached)

    spans = exporter.get_finished_spans()
    root = next(span for span in spans if span.name == SPAN_AGENT_RUN)
    child = next(span for span in spans if span.name == SPAN_MODEL_CALL)
    assert child.context.trace_id == root.context.trace_id
    assert child.parent is not None
    assert child.parent.span_id == root.context.span_id


def test_current_trace_context_is_none_without_active_span() -> None:
    """无活跃 recording span 时 enqueue 侧拿到 None，不写入 traceparent。"""

    assert current_trace_context() is None


def test_extract_without_trace_context_is_noop() -> None:
    """None 与空串都恢复出无效上下文，worker 侧零影响。"""

    for value in (None, ""):
        span_context = trace.get_current_span(extract_queue_context(value)).get_span_context()
        assert not span_context.is_valid
