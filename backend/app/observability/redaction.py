"""Span 属性白名单与异常事件脱敏。

span 只允许携带低基数枚举键：run/step/租户/模型/工具/状态/错误码/时长。
token、Authorization、正文、财务健康数据等任何白名单外的键一律丢弃，
并按键名累计到 ``gov_redaction_dropped_total``，作为脱敏兜底的观测信号。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Final

from opentelemetry.util.types import AttributeValue

from app.core.metrics import GOV_REDACTION_DROPPED_TOTAL

if TYPE_CHECKING:
    from sentry_sdk._types import Event, Hint

_KNOWN_DROPPED_KEYS = frozenset(
    {
        "prompt",
        "token",
        "content",
        "db.statement",
        "http.request.header.authorization",
        "http.request.header.cookie",
    }
)
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,120}$")

# span attributes 的键白名单。tenant.namespace 是规范键；tenant_id 是过渡期的
# 兼容键（查 tenants 表换 namespace 太重，先直接放 str(tenant_id)）。
ALLOWED_SPAN_ATTRIBUTE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "run_id",
        "step_id",
        "tenant_id",
        "tenant.namespace",
        "model",
        "tool",
        "status",
        "error_code",
        "duration_seconds",
        "duration_ms",
        "step_kind",
        "attempt",
        "approval_id",
        "http.route",
        "http.request.method",
        "http.response.status_code",
    }
)


def scrub_attributes(attrs: Mapping[str, AttributeValue]) -> dict[str, AttributeValue]:
    """按白名单过滤 span attributes，白名单外的键丢弃并计数。

    Args:
        attrs: 原始 span attributes 映射。

    Returns:
        只保留白名单键的新字典；输入顺序不影响输出。
    """

    scrubbed: dict[str, AttributeValue] = {}
    for key, value in attrs.items():
        if key in ALLOWED_SPAN_ATTRIBUTE_KEYS:
            scrubbed[key] = value
        else:
            # 任意键名也可能含用户输入，不能把它原样写进指标标签。
            GOV_REDACTION_DROPPED_TOTAL.inc(key=key if key in _KNOWN_DROPPED_KEYS else "other")
    return scrubbed


def scrub_sentry_event(event: Event, hint: Hint) -> Event:
    """重建最小异常事件；请求、正文、局部变量、面包屑和附件均不进入传输层。"""
    hint.pop("attachments", None)
    safe: Event = {"platform": "python", "level": "error"}
    event_id = event.get("event_id")
    if isinstance(event_id, str) and re.fullmatch(r"[0-9a-f]{32}", event_id):
        safe["event_id"] = event_id
    timestamp = event.get("timestamp")
    if isinstance(timestamp, datetime):
        safe["timestamp"] = timestamp
    release = event.get("release")
    if isinstance(release, str) and re.fullmatch(
        r"[0-9]+\.[0-9]+\.[0-9]+(?:[.+-][0-9a-z.]+)?", release
    ):
        safe["release"] = release
    environment = event.get("environment")
    if environment in {"production", "development", "test", "local"}:
        safe["environment"] = environment
    values = []
    for exception in event.get("exception", {}).get("values", []):
        kind = exception.get("type", "Error")
        if not isinstance(kind, str) or not _IDENTIFIER.fullmatch(kind):
            kind = "Error"
        frames = []
        for frame in exception.get("stacktrace", {}).get("frames", []):
            module = frame.get("module", "")
            if (
                not isinstance(module, str)
                or not module.startswith("app.")
                or not _IDENTIFIER.fullmatch(module)
            ):
                continue
            frames.append({"module": module, "lineno": frame.get("lineno"), "in_app": True})
        values.append({"type": kind, "value": "[redacted]", "stacktrace": {"frames": frames}})
    if values:
        safe["exception"] = {"values": values}
    else:
        safe["message"] = "Application error (details redacted)"
    return safe
