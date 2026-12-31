"""OTel 分布式追踪与指标导出的统一入口。

语义：
- ``OTEL_EXPORTER_OTLP_ENDPOINT``（settings 键 ``otel_exporter_otlp_endpoint``）
  为空 → ``setup()`` 返回 ``None``，不创建任何 provider / processor / 后台线程，
  主链路完全 no-op；
- 非空 → 构建全局 ``TracerProvider``，span 经白名单脱敏 processor 后由
  BatchSpanProcessor 以 OTLP/HTTP 推送到 Collector（observability/otelcol/config.yaml），
  并一次性开启 SQLAlchemy / Redis / httpx 的手工 instrumentation（幂等）。

FastAPI 在应用构造完成后通过 ``setup_app()`` 接入，必须早于首个 ASGI 请求；
lifespan 仅在退出时提交已采集数据。
"""

from __future__ import annotations

import os
import re
import threading
import uuid
from typing import TYPE_CHECKING, Final

from opentelemetry import metrics, trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.trace import Link, SpanContext, Status
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from app.core.config import settings
from app.observability.redaction import scrub_attributes, scrub_sentry_event

if TYPE_CHECKING:
    from fastapi import FastAPI

# 稳定的 span 名称；sandbox.start / artifact.store 由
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

_SPAN_NAMES = frozenset(
    {
        SPAN_AGENT_RUN,
        SPAN_CONTEXT_BUILD,
        SPAN_MODEL_CALL,
        SPAN_POLICY_EVALUATE,
        SPAN_APPROVAL_WAIT,
        SPAN_TOOL_EXECUTE,
        SPAN_SANDBOX_START,
        SPAN_ARTIFACT_STORE,
        SPAN_MEMORY_EXTRACT,
        "worker.execute",
        "api.request",
        "approval.request",
        "memory.retrieve",
    }
)

_SERVICE_NAME: Final = "yuanai-backend"
_SERVICE_NAMES: Final = frozenset(
    {
        _SERVICE_NAME,
        "yuanai-agent-worker",
        "yuanai-recovery-worker",
        "yuanai-memory-worker",
        "yuanai-automation-scheduler",
        "yuanai-node-sweeper",
    }
)
_TRACES_SUFFIX: Final = "/v1/traces"

# setup() 与库 instrumentation 的一次性开关；并发调用只允许初始化一次。
_SETUP_LOCK: Final = threading.Lock()
_PROVIDER: TracerProvider | None = None
_METER_PROVIDER: MeterProvider | None = None
_LIBRARIES_INSTRUMENTED: bool = False


def _safe_context(context: SpanContext) -> SpanContext:
    """导出仅保留链路标识；第三方 tracestate 不复制到外部系统。"""
    return SpanContext(context.trace_id, context.span_id, context.is_remote, context.trace_flags)


def _safe_resource(resource: Resource) -> Resource:
    """服务角色与进程随机标识可用于聚合，主机、环境自定义属性不外传。"""
    name = resource.attributes.get("service.name")
    attrs = {"service.name": name if name in _SERVICE_NAMES else _SERVICE_NAME}
    instance = resource.attributes.get("service.instance.id")
    if isinstance(instance, str):
        try:
            attrs["service.instance.id"] = str(uuid.UUID(instance))
        except ValueError:
            pass
    return Resource(attrs)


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
                name=span.name
                if span.name in _SPAN_NAMES
                else f"{span.kind.name.lower()}.operation",
                context=_safe_context(span.context) if span.context is not None else None,
                parent=_safe_context(span.parent) if span.parent is not None else None,
                resource=_safe_resource(span.resource),
                attributes=scrub_attributes(span.attributes or {}),
                events=[
                    Event(
                        "exception",
                        attributes={"exception.type": "Error"},
                        timestamp=event.timestamp,
                    )
                    for event in span.events
                    if event.name == "exception"
                ],
                links=[Link(_safe_context(link.context)) for link in span.links],
                kind=span.kind,
                instrumentation_scope=InstrumentationScope("yuanai"),
                status=Status(span.status.status_code),
                start_time=span.start_time,
                end_time=span.end_time,
            )
        )

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)


def setup(service_name: str | None = None) -> TracerProvider | None:
    """按配置初始化全局 TracerProvider；端点未配置时完全 no-op。

    Returns:
        已注册的全局 TracerProvider；端点为空返回 None 表示追踪关闭，
        调用方（main.py）据此跳过 FastAPI instrumentation。
    """

    global _PROVIDER, _METER_PROVIDER, _LIBRARIES_INSTRUMENTED
    endpoint = settings.otel_exporter_otlp_endpoint.strip()
    if not endpoint:
        return None
    with _SETUP_LOCK:
        if _PROVIDER is not None:
            return _PROVIDER
        os.environ.setdefault("OTEL_SEMCONV_STABILITY_OPT_IN", "http")
        resource = _safe_resource(
            Resource(
                {
                    "service.name": service_name
                    or os.environ.get("OTEL_SERVICE_NAME", _SERVICE_NAME),
                    "service.instance.id": str(uuid.uuid4()),
                }
            )
        )
        provider = TracerProvider(resource=resource)
        provider.add_span_processor(
            RedactingSpanProcessor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=_traces_endpoint(endpoint)))
            )
        )
        trace.set_tracer_provider(provider)
        _METER_PROVIDER = MeterProvider(
            resource=resource,
            metric_readers=[
                PeriodicExportingMetricReader(
                    OTLPMetricExporter(endpoint=_signal_endpoint(endpoint, "metrics")),
                    export_interval_millis=5000,
                )
            ],
            views=[
                View(
                    instrument_name="http.*",
                    attribute_keys={
                        "http.route",
                        "http.request.method",
                        "http.response.status_code",
                        "network.protocol.version",
                    },
                )
            ],
        )
        metrics.set_meter_provider(_METER_PROVIDER)
        _instrument_libraries(provider)
        _PROVIDER = provider
        return provider


def _traces_endpoint(endpoint: str) -> str:
    """把配置的 base URL 规范化为 OTLP/HTTP 的 traces 信号完整路径。

    Collector 约定后端指向 ``http://127.0.0.1:4318``；OTLPSpanExporter 的
    构造参数要求含信号路径，因此这里统一补 ``/v1/traces``（已带路径时不重复）。
    """

    return _signal_endpoint(endpoint, "traces")


def _signal_endpoint(endpoint: str, signal: str) -> str:
    """从同一配置派生两类 OTLP 信号路径，兼容已经包含 traces 后缀的端点。"""
    base = endpoint.rstrip("/")
    if base.endswith(_TRACES_SUFFIX):
        base = base[: -len(_TRACES_SUFFIX)]
    return f"{base}/v1/{signal}"


def setup_app(app: FastAPI) -> None:
    """在首个 ASGI 请求前安装遥测；lifespan 内安装会错过已构造的中间件栈。"""
    setup_errors()
    provider = setup()
    if provider is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=provider,
            meter_provider=_METER_PROVIDER,
            exclude_spans=["receive", "send"],
        )


def setup_errors() -> None:
    """只在配置自托管 DSN 时启用错误上报，所有事件在传输前重建为诊断元数据。"""
    if not settings.sentry_dsn:
        return
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        before_send=scrub_sentry_event,
        before_breadcrumb=lambda _breadcrumb, _hint: None,
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size="never",
        auto_session_tracking=False,
        send_client_reports=False,
        traces_sample_rate=0,
        release="0.2.0",
    )


def flush() -> None:
    """退出前有界提交已采集数据；无端点时不创建线程或发送请求。"""
    if _PROVIDER is not None:
        _PROVIDER.force_flush(timeout_millis=5000)
    if _METER_PROVIDER is not None:
        _METER_PROVIDER.force_flush(timeout_millis=5000)
    if settings.sentry_dsn:
        import sentry_sdk

        sentry_sdk.flush(timeout=5)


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
    return validate_trace_context(carrier.get("traceparent"))


def validate_trace_context(value: str | None) -> str | None:
    """只接收无扩展字段的 W3C traceparent，零标识、任意头和正文均拒绝。"""
    if not value or re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}", value) is None:
        return None
    context = TraceContextTextMapPropagator().extract({"traceparent": value})
    return value if trace.get_current_span(context).get_span_context().is_valid else None


def extract_queue_context(trace_context: str | None) -> Context:
    """从队列项携带的 traceparent 恢复 span 上下文，供 worker 侧续链。

    Args:
        trace_context: 队列项里的 W3C traceparent；旧负载为 None。

    Returns:
        恢复出的上下文；无值时返回不含有效 span 的空上下文（attach 为 no-op）。
    """

    validated = validate_trace_context(trace_context)
    if validated is None:
        return Context()
    return TraceContextTextMapPropagator().extract({"traceparent": validated})
