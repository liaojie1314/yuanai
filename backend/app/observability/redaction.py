"""Span attribute 白名单脱敏（Phase 8 spec §10.2）。

span 只允许携带低基数枚举键：run/step/租户/模型/工具/状态/错误码/时长。
token、Authorization、正文、财务健康数据等任何白名单外的键一律丢弃，
并按键名累计到 ``gov_redaction_dropped_total``，作为脱敏兜底的观测信号。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from opentelemetry.util.types import AttributeValue

from app.core.metrics import GOV_REDACTION_DROPPED_TOTAL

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
            GOV_REDACTION_DROPPED_TOTAL.inc(key=key)
    return scrubbed
