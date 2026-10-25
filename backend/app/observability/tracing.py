"""OTel 分布式追踪的统一入口（Phase 8 spec §10.1/§10.2）。

语义：
- ``OTEL_EXPORTER_OTLP_ENDPOINT``（settings 键 ``otel_exporter_otlp_endpoint``）
  为空 → ``setup()`` 返回 ``None``，不创建任何 provider / processor / 后台线程，
  主链路完全 no-op；
- 非空 → 构建全局 ``TracerProvider``，span 经白名单脱敏 processor 后由
  BatchSpanProcessor 以 OTLP/HTTP 推送到 Collector（observability/otelcol/config.yaml），
  并一次性开启 SQLAlchemy / Redis / httpx 的手工 instrumentation（幂等）。

FastAPI 的 instrumentation 由 ``main.py`` 在 lifespan 中按返回值显式开关，
保持与上述库一致的手工可控模式。
"""

from __future__ import annotations

import threading
from typing import Final

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from app.core.config import settings
from app.observability.redaction import scrub_attributes

# spec §10.2 规定的 span 命名清单；sandbox.start / artifact.store 由
# 工具与沙箱侧埋点使用，先纳入统一词汇表避免命名漂移。
SPAN_AGENT_RUN: Final = "agent.run"
SPAN_CONTEXT_BUILD: Final = "context.build"
SPAN_MODEL_CALL: Final = "model.call"
SPAN_POLICY_EVALUATE: Final = "policy.evaluate"
SPAN_APPROVAL_WAIT: Final = "approval.wait"
SPAN_TOOL_EXECUTE: Final = "tool.execute"
SPAN_SANDBOX_START: Final = "sandbox.start"
SPAN_ARTIFACT_STORE: Final = "artifact.store"
SPAN_MEMORY_EXTRACT: Final = "memory.extract"

_SERVICE_NAME: Final = "yuanai-backend"
_TRACES_SUFFIX: Final = "/v1/traces"

# setup() 与库 instrumentation 的一次性开关；并发调用只允许初始化一次。
_SETUP_LOCK: Final = threading.Lock()
_PROVIDER: TracerProvider | None = None
_LIBRARIES_INSTRUMENTED: bool = False


class RedactingSpanProcessor(SpanProcessor):
    """包装内层 processor，在 on_end 时按白名单脱敏 span attributes。

    脱敏在导出前的最后一环执行：instrumentation（http/sqlalchemy 等）自动
    注入的键与业务侧手滑塞入的键都会被统一过滤并计数。
    """

    def __init__(self, inner: SpanProcessor) -> None:
        self._inner = inner

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        self._inner.on_start(span, parent_context)

    def on_end(self, span: ReadableSpan) -> None:
        # 用白名单后的 attributes 重建一份只读导出记录，交给内层 processor。
        self._inner.on_end(
            ReadableSpan(
                name=span.name,
                context=span.context,
                parent=span.parent,
                resource=span.resource,
                attributes=scrub_attributes(span.attributes or {}),
                events=span.events,
                links=span.links,
                kind=span.kind,
                instrumentation_scope=span.instrumentation_scope,
                status=span.status,
                start_time=span.start_time,
                end_time=span.end_time,
            )
        )

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)


def setup() -> TracerProvider | None:
    """按配置初始化全局 TracerProvider；端点未配置时完全 no-op。

    Returns:
        已注册的全局 TracerProvider；端点为空返回 None 表示追踪关闭，
        调用方（main.py）据此跳过 FastAPI instrumentation。
    """

    global _PROVIDER, _LIBRARIES_INSTRUMENTED
    endpoint = settings.otel_exporter_otlp_endpoint.strip()
    if not endpoint:
        return None
    with _SETUP_LOCK:
        if _PROVIDER is not None:
            return _PROVIDER
        provider = TracerProvider(resource=Resource.create({"service.name": _SERVICE_NAME}))
        provider.add_span_processor(
            RedactingSpanProcessor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=_traces_endpoint(endpoint)))
            )
        )
        trace.set_tracer_provider(provider)
        _instrument_libraries(provider)
        _PROVIDER = provider
        return provider


def _traces_endpoint(endpoint: str) -> str:
    """把配置的 base URL 规范化为 OTLP/HTTP 的 traces 信号完整路径。

    Collector 约定后端指向 ``http://127.0.0.1:4318``；OTLPSpanExporter 的
    构造参数要求含信号路径，因此这里统一补 ``/v1/traces``（已带路径时不重复）。
    """

    if endpoint.endswith(_TRACES_SUFFIX):
        return endpoint
    return endpoint.rstrip("/") + _TRACES_SUFFIX


def _instrument_libraries(provider: TracerProvider) -> None:
    """一次性开启 SQLAlchemy / Redis / httpx 的手工 instrumentation（幂等）。

    不使用自动 instrument_env：库级开关只在追踪启用时执行一次，
    保证「无端点零开销、有端点可控」的行为面。FastAPI 由 main.py 处理。
    """

    global _LIBRARIES_INSTRUMENTED
    if _LIBRARIES_INSTRUMENTED:
        return
    # 延迟导入：no-op 模式下不加载 instrumentation 与数据库模块。
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.redis import RedisInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    from app.core.database import engine

    SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine, tracer_provider=provider)
    RedisInstrumentor().instrument(tracer_provider=provider)
    HTTPXClientInstrumentor().instrument(tracer_provider=provider)
    _LIBRARIES_INSTRUMENTED = True


def current_trace_context() -> str | None:
    """返回当前 span 的 W3C traceparent；无活跃上下文时返回 None。

    enqueue 侧用它把当前链路写进队列项；无 span 时 Carrier 为空，
    不产生任何写入。
    """

    carrier: dict[str, str] = {}
    TraceContextTextMapPropagator().inject(carrier)
    return carrier.get("traceparent")


def extract_queue_context(trace_context: str | None) -> Context:
    """从队列项携带的 traceparent 恢复 span 上下文，供 worker 侧续链。

    Args:
        trace_context: 队列项里的 W3C traceparent；旧负载为 None。

    Returns:
        恢复出的上下文；无值时返回不含有效 span 的空上下文（attach 为 no-op）。
    """

    if not trace_context:
        return Context()
    return TraceContextTextMapPropagator().extract({"traceparent": trace_context})
