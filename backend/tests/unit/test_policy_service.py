"""策略合并与判定的纯函数测试。"""

from app.services.governance.policy_service import (
    EffectivePolicy,
    merge_rules,
    tool_decision,
    validate_rules,
)
from app.tools.contracts import ToolRisk, ToolSpec


def _spec(
    name: str = "demo", risk: ToolRisk = ToolRisk.read, classification: str = "personal"
) -> ToolSpec:
    return ToolSpec(
        name=name,
        version="1.0.0",
        description="测试工具",
        input_schema={"type": "object"},
        risk_level=risk,
        data_classification=classification,  # type: ignore[arg-type]
        data_region="local",
        execution_location="cloud",
    )


def test_merge_numeric_takes_min() -> None:
    merged = merge_rules(
        {"limits": {"max_steps": 12, "max_duration_seconds": 900}},
        {"limits": {"max_steps": 5}},
    )
    assert merged["limits"] == {"max_steps": 5, "max_duration_seconds": 900}


def test_merge_allow_lists_intersect_deny_union() -> None:
    merged = merge_rules(
        {"allowed_tools": ["a", "b"], "denied_tools": ["x"]},
        {"allowed_tools": ["b", "c"], "denied_tools": ["y"]},
    )
    assert merged["allowed_tools"] == ["b"]
    assert sorted(merged["denied_tools"]) == ["x", "y"]


def test_merge_none_means_unlimited() -> None:
    assert merge_rules({"allowed_tools": None}, {"allowed_tools": ["a"]})["allowed_tools"] == ["a"]
    assert merge_rules({"allowed_tools": ["a"]}, {})["allowed_tools"] == ["a"]


def test_merge_rank_ceilings_tighten() -> None:
    looser = merge_rules(
        {"max_risk_without_approval": "reversible_write"},
        {"max_risk_without_approval": "local_write"},
    )
    assert looser["max_risk_without_approval"] == "local_write"
    cls = merge_rules(
        {"data_classification_ceiling": "restricted"},
        {"data_classification_ceiling": "sensitive"},
    )
    assert cls["data_classification_ceiling"] == "sensitive"


def test_tool_decision_matrix() -> None:
    base = EffectivePolicy(rules={})
    assert tool_decision(_spec(), base) == (True, None)

    denied_list = EffectivePolicy(rules={"denied_tools": ["demo"]})
    assert tool_decision(_spec(), denied_list) == (False, "TOOL_DENIED")

    allowlist = EffectivePolicy(rules={"allowed_tools": ["other"]})
    assert tool_decision(_spec(), allowlist) == (False, "TOOL_NOT_ALLOWED")

    ceiling = EffectivePolicy(rules={"data_classification_ceiling": "public"})
    assert tool_decision(_spec(classification="sensitive"), ceiling) == (
        False,
        "DATA_CLASSIFICATION_DENIED",
    )

    risk_cap = EffectivePolicy(rules={"max_risk_without_approval": "read"})
    assert tool_decision(_spec(risk=ToolRisk.local_write), risk_cap) == (
        False,
        "TOOL_APPROVAL_REQUIRED",
    )


def test_validate_rules_rejects_unknown_and_bad_values() -> None:
    errors = validate_rules(
        {
            "unknown_key": 1,
            "allowed_tools": "not-a-list",
            "max_risk_without_approval": "nope",
            "data_classification_ceiling": "top-secret",
            "budgets": 3,
        }
    )
    assert len(errors) == 5
    assert validate_rules({"denied_tools": ["x"]}) == []
