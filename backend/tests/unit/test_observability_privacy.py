"""导出边界必须覆盖所有遥测载荷，异常正文不能绕过属性白名单。"""

import json

import pytest
import sentry_sdk
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Link, SpanContext, Status, StatusCode, TraceFlags, TraceState
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from app.core import metrics as runtime_metrics
from app.observability import tracing
from app.observability.redaction import scrub_attributes, scrub_sentry_event
from app.observability.tracing import RedactingSpanProcessor, validate_trace_context


def test_export_removes_exception_resource_link_and_name_content() -> None:
    """自动插桩的事件、状态、资源、链接与动态名字都不能携带输入正文。"""
    marker = "private-canary-authorization-cookie-body"
    exporter = InMemorySpanExporter()
    provider = TracerProvider(
        resource=Resource({"service.name": "yuanai-backend", "token": marker})
    )
    provider.add_span_processor(RedactingSpanProcessor(SimpleSpanProcessor(exporter)))
    tracer = provider.get_tracer("yuanai-test")
    linked = SpanContext(
        1,
        2,
        is_remote=True,
        trace_flags=TraceFlags(TraceFlags.SAMPLED),
        trace_state=TraceState([("vendor", marker)]),
    )
    with tracer.start_as_current_span(
        marker,
        attributes={"run_id": "run-1", "prompt": marker},
        links=[Link(linked, attributes={"content": marker})],
    ) as span:
        span.record_exception(ValueError(marker))
        span.add_event(marker, {"content": marker})
        span.set_status(Status(StatusCode.ERROR, marker))
    (exported,) = exporter.get_finished_spans()
    assert marker not in exported.to_json()
    assert exported.status.status_code is StatusCode.ERROR
    assert exported.attributes == {"run_id": "run-1"}
    assert exported.links[0].context.trace_id == linked.trace_id
    assert not exported.links[0].context.trace_state
    provider.shutdown()


def test_unknown_attribute_names_never_become_metric_labels() -> None:
    """攻击者控制的属性键不能通过脱敏计数器泄漏或制造无限基数。"""
    marker = "private-canary-from-dynamic-attribute-key"
    scrub_attributes({marker: "value"})
    assert marker not in runtime_metrics.render_metrics()


@pytest.mark.parametrize(
    "value",
    [
        "Cookie: private",
        "00-" + "0" * 32 + "-b7ad6b7169203331-01",
        "00-0af7651916cd43dd8448eb211c80319c-" + "0" * 16 + "-01",
        "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-03\nbaggage=private",
    ],
)
def test_trace_context_cannot_carry_other_headers_or_invalid_ids(value: str) -> None:
    """持久化上下文与队列续链只接受必要的W3C字段。"""
    assert validate_trace_context(value) is None


def test_sentry_transport_only_receives_redacted_diagnostics() -> None:
    """真正经过 SDK 的异常事件在 envelope 输出中不含正文、请求、变量或附件。"""
    captured: list[bytes] = []

    class CaptureTransport(Transport):
        def capture_envelope(self, envelope: Envelope) -> None:
            captured.append(envelope.serialize())

    marker = "private-sentry-canary"
    hint = {"attachments": [marker]}
    event = {
        "message": marker,
        "user": {"email": marker},
        "request": {"data": marker},
        "extra": {"body": marker},
        "breadcrumbs": {"values": [{"message": marker}]},
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": marker,
                    "stacktrace": {
                        "frames": [
                            {
                                "module": "app.service",
                                "lineno": 12,
                                "vars": {"token": marker},
                                "filename": marker,
                            }
                        ]
                    },
                }
            ]
        },
    }
    with sentry_sdk.init(
        dsn="http://public@127.0.0.1/1",
        transport=CaptureTransport(),
        before_send=scrub_sentry_event,
        default_integrations=False,
        send_client_reports=False,
        auto_session_tracking=False,
    ):
        sentry_sdk.capture_event(event, hint=hint)
        sentry_sdk.flush()
    assert captured
    assert marker.encode() not in b"".join(captured)
    assert b"ValueError" in b"".join(captured)


def test_pre_request_instrumentation_exports_http_spans_and_metrics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实 ASGI 请求在首请求前完成安装时同时产出 trace 与 HTTP 直方图。"""
    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[reader])
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(RedactingSpanProcessor(SimpleSpanProcessor(exporter)))
    monkeypatch.setattr(tracing, "setup", lambda: provider)
    monkeypatch.setattr(tracing, "setup_errors", lambda: None)
    monkeypatch.setattr(tracing, "_METER_PROVIDER", meter_provider)
    app = FastAPI()

    @app.get("/probe/{item}")
    def probe(item: str) -> dict[str, bool]:
        return {"ok": bool(item)}

    tracing.setup_app(app)
    with TestClient(app) as client:
        assert client.get("/probe/private-item?token=private-query").status_code == 200
    spans = exporter.get_finished_spans()
    assert spans and all("private-" not in span.to_json() for span in spans)
    data = reader.get_metrics_data()
    assert data is not None
    assert any(
        "http.server" in metric.name
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
    )
    provider.shutdown()
    meter_provider.shutdown()


def test_worker_metrics_bridge_preserves_values_and_histogram_buckets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """现有业务埋点的实际增量进入 SDK，计数、桶与旧 Prometheus 出口一致。"""
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    monkeypatch.setattr(runtime_metrics.otel_metrics, "get_meter", provider.get_meter)
    counter = runtime_metrics.Counter("probe_runs_total", "probe", ("status",))
    histogram = runtime_metrics.Histogram(
        "probe_duration_seconds", "probe", buckets=(1.0, 600.0, 1200.0)
    )
    counter.inc(2, status="succeeded")
    histogram.observe(700)
    data = reader.get_metrics_data()
    assert data is not None
    measurements = {
        metric.name: metric.data.to_json()
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
    }
    assert '"value": 2' in measurements["probe_runs_total"]
    assert json.loads(measurements["probe_duration_seconds"])["data_points"][0][
        "bucket_counts"
    ] == [0, 0, 1, 0]
    assert 'probe_runs_total{status="succeeded"} 2' in "\n".join(counter.render())
    provider.shutdown()
