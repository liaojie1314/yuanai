"""可观测性模块：OTel 分布式追踪与 span attribute 白名单脱敏。

无 OTLP 端点配置时全部 no-op，主链路零影响（Phase 8 spec §10.1）。
"""

from app.observability.redaction import ALLOWED_SPAN_ATTRIBUTE_KEYS, scrub_attributes
from app.observability.tracing import (
    SPAN_AGENT_RUN,
    SPAN_APPROVAL_WAIT,
    SPAN_ARTIFACT_STORE,
    SPAN_CONTEXT_BUILD,
    SPAN_MEMORY_EXTRACT,
    SPAN_MODEL_CALL,
    SPAN_POLICY_EVALUATE,
    SPAN_SANDBOX_START,
    SPAN_TOOL_EXECUTE,
    RedactingSpanProcessor,
    current_trace_context,
    extract_queue_context,
    setup,
)

__all__ = [
    "ALLOWED_SPAN_ATTRIBUTE_KEYS",
    "RedactingSpanProcessor",
    "SPAN_AGENT_RUN",
    "SPAN_APPROVAL_WAIT",
    "SPAN_ARTIFACT_STORE",
    "SPAN_CONTEXT_BUILD",
    "SPAN_MEMORY_EXTRACT",
    "SPAN_MODEL_CALL",
    "SPAN_POLICY_EVALUATE",
    "SPAN_SANDBOX_START",
    "SPAN_TOOL_EXECUTE",
    "current_trace_context",
    "extract_queue_context",
    "scrub_attributes",
    "setup",
]
