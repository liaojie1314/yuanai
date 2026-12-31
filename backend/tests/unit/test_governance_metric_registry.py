"""治理指标只注册一次，渲染结果保持 Prometheus 文本协议。"""

from app.core.metrics import render_metrics
from app.services.governance import gov_metrics


def test_governance_metric_declarations_are_unique() -> None:
    """重复 HELP/TYPE 会让抓取器拒绝数据，兼容导出必须复用实例。"""
    from app.core import metrics

    assert gov_metrics.GOV_REDACTION_DROPPED_TOTAL is metrics.GOV_REDACTION_DROPPED_TOTAL
    lines = render_metrics().splitlines()
    for prefix in ("# HELP ", "# TYPE "):
        names = [line.split()[2] for line in lines if line.startswith(prefix)]
        assert len(names) == len(set(names))
