"""跨审批 HTTP 请求与恢复片段的 trace 必须由数据库持久上下文续接。"""

import json

import pytest
from httpx import AsyncClient
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import agent as agent_api
from app.models import User
from app.models.agent_run import AgentRunStatus
from app.models.approval import ApprovalRequest
from app.models.tenant import Tenant
from app.observability.tracing import RedactingSpanProcessor, extract_queue_context
from app.services.agent.coordinator import AgentCoordinator
from app.services.agent.event_service import EventStore
from app.services.agent.queue import AgentQueue
from app.services.ai_service import (
    ContentDelta,
    ModelCompleted,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallStart,
)
from app.tools.contracts import ToolRisk, ToolSpec
from app.tools.registry import ToolRegistry
from tests.conftest import TestSessionLocal
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_kill_switch import _persisted_run
from tests.integration.test_tracing_spans import ModelScript
from tests.unit.test_agent_runtime_workers import FakeRedis


async def test_approval_http_resume_keeps_run_trace(
    db: AsyncSession,
    test_user: User,
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实审批接口重新入队后，工具执行仍在原 Run 链上，等待由持久时间戳计时。"""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(RedactingSpanProcessor(SimpleSpanProcessor(exporter)))
    tracer = provider.get_tracer("tracing-approval")
    monkeypatch.setattr(trace, "get_tracer", provider.get_tracer)
    queue = AgentQueue(FakeRedis())
    monkeypatch.setattr(agent_api, "AgentQueue", lambda: queue)
    monkeypatch.setattr(
        agent_api, "_events", EventStore(session_factory=TestSessionLocal, queue=queue)
    )
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="approval_probe",
            description="合成写操作，不触及用户文件",
            input_schema={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            risk_level=ToolRisk.external_side_effect,
            execution_location="cloud",
            data_region="local",
        ),
        lambda args, _context: {"echo": args["text"]},
    )
    tool_round = [
        ToolCallStart(tool_call_id="one", name="approval_probe"),
        ToolCallArgumentsDelta(tool_call_id="one", args_chunk=json.dumps({"text": "synthetic"})),
        ToolCallEnd(tool_call_id="one"),
        ModelCompleted(finish_reason="tool_calls"),
    ]
    model = ModelScript(
        [tool_round, tool_round, [ContentDelta(token="completed"), ModelCompleted()]]
    )
    run = await _persisted_run(db, test_user)
    await db.commit()
    with tracer.start_as_current_span("api.request"):
        result = await AgentCoordinator(
            model_stream=model, tool_registry=registry, tracer=tracer
        ).run(run, db=db)
        await db.commit()
    assert result.status is AgentRunStatus.waiting_approval
    snapshot = await client.get(f"/api/v1/agent/runs/{run.id}", headers=auth_headers)
    assert snapshot.status_code == 200
    assert "traceContext" not in snapshot.text and "trace_context" not in snapshot.text
    first_span = next(span for span in exporter.get_finished_spans() if span.name == "agent.run")
    namespace = await db.scalar(select(Tenant.namespace).where(Tenant.id == run.tenant_id))
    assert first_span.attributes["tenant.namespace"] == namespace
    assert "tenant_id" not in first_span.attributes
    approval = await db.scalar(select(ApprovalRequest).where(ApprovalRequest.run_id == run.id))
    assert approval is not None
    with tracer.start_as_current_span("api.request"):
        response = await client.post(
            f"/api/v1/agent/approvals/{approval.id}",
            json={"decision": "approve"},
            headers=auth_headers,
        )
    assert response.status_code == 200, response.text
    assert "trace_context" not in response.text and "traceContext" not in response.text
    item = await queue.dequeue()
    assert item is not None
    recovered = extract_queue_context(item.trace_context)
    assert (
        trace.get_current_span(recovered).get_span_context().trace_id == first_span.context.trace_id
    )
    await db.refresh(run, ["steps", "status", "trace_context"])
    attached = otel_context.attach(recovered)
    try:
        result = await AgentCoordinator(
            model_stream=model, tool_registry=registry, tracer=tracer
        ).run(run, db=db, approval_id=approval.id)
        await db.commit()
    finally:
        otel_context.detach(attached)
    assert result.status is AgentRunStatus.succeeded
    spans = exporter.get_finished_spans()
    flow = [
        span
        for span in spans
        if span.name in {"agent.run", "model.call", "tool.execute", "approval.wait"}
    ]
    assert {span.name for span in flow} == {
        "agent.run",
        "model.call",
        "tool.execute",
        "approval.wait",
    }
    assert all(span.context.trace_id == first_span.context.trace_id for span in flow)
    waiting = next(span for span in flow if span.name == "approval.wait")
    assert waiting.attributes["approval_id"] == str(approval.id)
    assert waiting.end_time > waiting.start_time
    provider.shutdown()
