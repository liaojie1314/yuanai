"""Span attribute 白名单脱敏单元测试。"""

from __future__ import annotations

from app.core.metrics import GOV_REDACTION_DROPPED_TOTAL, render_metrics
from app.observability.redaction import ALLOWED_SPAN_ATTRIBUTE_KEYS, scrub_attributes


def _dropped_total(key: str) -> float:
    """从渲染出的 Prometheus 文本读取指定键的丢弃计数。"""

    prefix = "gov_redaction_dropped_total{"
    for line in render_metrics().splitlines():
        if line.startswith(prefix) and f'key="{key}"' in line:
            return float(line.rsplit(" ", 1)[1])
    return 0.0


def test_whitelisted_keys_are_preserved() -> None:
    """白名单内的键（含非字符串值）原样保留。"""

    scrubbed = scrub_attributes(
        {
            "run_id": "run-1",
            "step_id": 3,
            "tenant_id": "t-1",
            "tenant.namespace": "personal-ns",
            "model": "agnes-2.5-flash",
            "tool": "echo",
            "status": "succeeded",
            "error_code": "MODEL_FAILED",
            "duration_seconds": 1.5,
            "attempt": 2,
        }
    )

    assert scrubbed == {
        "run_id": "run-1",
        "step_id": 3,
        "tenant_id": "t-1",
        "tenant.namespace": "personal-ns",
        "model": "agnes-2.5-flash",
        "tool": "echo",
        "status": "succeeded",
        "error_code": "MODEL_FAILED",
        "duration_seconds": 1.5,
        "attempt": 2,
    }


def test_sensitive_and_unknown_keys_are_dropped_and_counted() -> None:
    """token / prompt / 正文等敏感键与任意未知键都丢弃，且逐键计数递增。"""

    sensitive_keys = ("prompt", "token", "content", "db.statement")
    before = {key: _dropped_total(key) for key in sensitive_keys}

    scrubbed = scrub_attributes(
        {
            "run_id": "run-1",
            "prompt": "用户的原始提问",
            "token": "sk-secret",
            "content": "模型正文",
            "db.statement": "SELECT * FROM messages",
        }
    )

    assert scrubbed == {"run_id": "run-1"}
    for key in sensitive_keys:
        assert _dropped_total(key) == before[key] + 1


def test_scrub_empty_mapping_is_noop() -> None:
    """空映射原样返回空字典。"""

    assert scrub_attributes({}) == {}


def test_allowlist_only_contains_lowercase_enum_keys() -> None:
    """白名单全部是小写下划线/点分枚举键，避免任意大写或动态键混入。"""

    assert ALLOWED_SPAN_ATTRIBUTE_KEYS == {key.lower() for key in ALLOWED_SPAN_ATTRIBUTE_KEYS}
    assert len(ALLOWED_SPAN_ATTRIBUTE_KEYS) > 0


def test_counter_registered_with_label() -> None:
    """gov_redaction_dropped_total 以 (key,) 为标签注册进指标注册表。"""

    assert GOV_REDACTION_DROPPED_TOTAL.name == "gov_redaction_dropped_total"
    assert GOV_REDACTION_DROPPED_TOTAL.labelnames == ("key",)
