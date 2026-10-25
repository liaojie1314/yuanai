"""策略服务：层级合并（只紧不松）、版本钉住与数据分级执行（phase-8 §6/§10）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.policy import PolicyScope, PolicyVersion
from app.tools.contracts import ToolRisk, ToolSpec

# rules JSON 的合法键（写入校验与合并遍历共用）
RULE_KEYS = (
    "allowed_tools",  # None = 全部；列表 = 白名单（交集收紧）
    "denied_tools",  # 黑名单（并集收紧）
    "max_risk_without_approval",  # 无审批可自动执行的最高风险
    "data_classification_ceiling",  # 允许处理的最高数据分级
    "allowed_data_regions",  # 数据允许出境的区域（默认单区域 ["local"]）
    "allowed_domains",  # 外联域名白名单（None = 不限）
    "budgets",  # {max_tokens_per_run, max_cost_cny_per_run}
    "limits",  # {max_steps, max_duration_seconds, max_concurrency}
    "retention",  # {conversations_days, tool_log_days, artifact_days}
    "trace_content_level",  # none | metadata | full
)

DATA_CLASSIFICATION_LEVELS = ("public", "personal", "sensitive", "restricted")
RISK_ORDER = (
    ToolRisk.read,
    ToolRisk.local_write,
    ToolRisk.reversible_write,
    ToolRisk.external_side_effect,
    ToolRisk.destructive,
    ToolRisk.financial,
    ToolRisk.privileged,
)
_RISK_RANK: dict[Any, int] = {risk: index for index, risk in enumerate(RISK_ORDER)}
_CLASS_RANK: dict[Any, int] = {name: index for index, name in enumerate(DATA_CLASSIFICATION_LEVELS)}


@dataclass(frozen=True, slots=True)
class EffectivePolicy:
    """合并后的生效策略与其来源版本（Run 启动时钉住）。"""

    rules: dict[str, Any]
    source_version_ids: dict[str, int] = field(default_factory=dict)


def _min_or_none(a: Any, b: Any) -> Any:
    """数值取较小者；None 表示不限。"""

    if a is None:
        return b
    if b is None:
        return a
    return a if a <= b else b


def _intersect_or_none(a: Any, b: Any) -> Any:
    """白名单取交集；None = 不限（全集）。"""

    if a is None:
        return b
    if b is None:
        return a
    return sorted(set(a) & set(b))


def _rank_min_or_none(  # noqa: ANN202
    current: str | None, incoming: str | None, ranks: dict[Any, int]
) -> str | None:
    """等级取更严（rank 更小）者；None = 不限。"""

    if current is None:
        return incoming
    if incoming is None:
        return current
    return current if ranks[current] <= ranks[incoming] else incoming


def merge_rules(lower: dict[str, Any], upper: dict[str, Any]) -> dict[str, Any]:
    """把上层策略并入下层结果；上层只能收紧。

    数值/等级取更严、白名单交集、黑名单并集；未知键原样覆盖（向前兼容）。
    """

    merged: dict[str, Any] = dict(lower)
    for key, value in upper.items():
        if key not in RULE_KEYS:
            merged[key] = value
            continue
        if key in {"allowed_tools", "allowed_domains", "allowed_data_regions"}:
            merged[key] = _intersect_or_none(merged.get(key), value)
        elif key == "denied_tools":
            a, b = merged.get(key), value
            merged[key] = sorted(set(a or []) | set(b or [])) if (a or b) else []
        elif key in {"max_risk_without_approval"}:
            merged[key] = _rank_min_or_none(merged.get(key), value, _RISK_RANK)
        elif key in {"data_classification_ceiling"}:
            merged[key] = _rank_min_or_none(merged.get(key), value, _CLASS_RANK)
        elif key in {"budgets", "limits", "retention"}:
            base = dict(merged.get(key) or {})
            for sub, sub_value in (value or {}).items():
                base[sub] = _min_or_none(base.get(sub), sub_value)
            merged[key] = base
        else:
            merged[key] = value
    return merged


async def latest_version(
    db: AsyncSession,
    scope: PolicyScope,
    tenant_id: object | None = None,
    user_id: object | None = None,
    assistant_id: object | None = None,
) -> PolicyVersion | None:
    """取某作用域当前生效（版本号最大）的策略；无任何版本返回 None。"""

    stmt = select(PolicyVersion).where(PolicyVersion.scope == scope.value)
    for column, value in (
        (PolicyVersion.tenant_id, tenant_id),
        (PolicyVersion.user_id, user_id),
        (PolicyVersion.assistant_id, assistant_id),
    ):
        stmt = stmt.where(column == value if value is not None else column.is_(None))
    stmt = stmt.order_by(PolicyVersion.version.desc()).limit(1)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def resolve(
    db: AsyncSession,
    tenant_id: object | None = None,
    user_id: object | None = None,
    assistant_id: object | None = None,
) -> EffectivePolicy:
    """按 platform → tenant → user → assistant 逐层合并出生效策略。

    无任何策略行时返回空规则（沿用现有 Phase 5 行为，兼容存量）。
    """

    layers: list[tuple[PolicyScope, tuple[object | None, ...]]] = [
        (PolicyScope.platform, (None, None, None)),
        (PolicyScope.tenant, (tenant_id, None, None)),
        (PolicyScope.user, (tenant_id, user_id, None)),
        (PolicyScope.assistant, (tenant_id, user_id, assistant_id)),
    ]
    rules: dict[str, Any] = {}
    versions: dict[str, int] = {}
    for scope, keys in layers:
        if scope is PolicyScope.tenant and tenant_id is None:
            continue
        if scope is PolicyScope.user and user_id is None:
            continue
        if scope is PolicyScope.assistant and assistant_id is None:
            continue
        version = await latest_version(db, scope, *keys)
        if version is not None:
            rules = merge_rules(rules, version.rules or {})
            versions[scope.value] = version.id
    return EffectivePolicy(rules=rules, source_version_ids=versions)


def tool_decision(spec: ToolSpec, policy: EffectivePolicy) -> tuple[bool, str | None]:
    """按生效策略判定工具可否执行（Phase 5 风险边界之上的治理层）。

    返回 (allowed, 拒绝码)；None 表示放行。
    """

    rules = policy.rules
    allowed = rules.get("allowed_tools")
    if allowed is not None and spec.name not in allowed:
        return False, "TOOL_NOT_ALLOWED"
    if spec.name in (rules.get("denied_tools") or []):
        return False, "TOOL_DENIED"
    ceiling = rules.get("data_classification_ceiling")
    classification = getattr(spec, "data_classification", None)
    if ceiling is not None and classification is not None:
        if _CLASS_RANK[classification] > _CLASS_RANK[ceiling]:
            return False, "DATA_CLASSIFICATION_DENIED"
    # 风险上限：超过 max_risk_without_approval 的工具需要审批（沿用既有 Approval 链路）
    max_risk = rules.get("max_risk_without_approval")
    if max_risk is not None and _RISK_RANK[spec.risk_level] > _RISK_RANK[max_risk]:
        return False, "TOOL_APPROVAL_REQUIRED"
    return True, None


def domain_allowed(url_host: str, policy: EffectivePolicy) -> bool:
    """外联域名白名单检查；未配置 = 不限。"""

    allowed = policy.rules.get("allowed_domains")
    if allowed is None:
        return True
    return url_host in allowed


def validate_rules(rules: dict[str, Any]) -> list[str]:
    """写入前的 rules 结构校验，返回错误清单（空 = 合法）。"""

    errors: list[str] = []
    for key in rules:
        if key not in RULE_KEYS:
            errors.append(f"未知策略键: {key}")
    for key in ("allowed_tools", "denied_tools", "allowed_domains", "allowed_data_regions"):
        value = rules.get(key)
        if value is not None and not isinstance(value, list):
            errors.append(f"{key} 必须是列表或 null")
    risk = rules.get("max_risk_without_approval")
    if risk is not None and risk not in {r.value for r in RISK_ORDER}:
        errors.append("max_risk_without_approval 非法")
    ceiling = rules.get("data_classification_ceiling")
    if ceiling is not None and ceiling not in DATA_CLASSIFICATION_LEVELS:
        errors.append("data_classification_ceiling 非法")
    for group in ("budgets", "limits", "retention"):
        value = rules.get(group)
        if value is not None and not isinstance(value, dict):
            errors.append(f"{group} 必须是对象或 null")
    return errors


__all__ = [
    "DATA_CLASSIFICATION_LEVELS",
    "EffectivePolicy",
    "RULE_KEYS",
    "domain_allowed",
    "latest_version",
    "merge_rules",
    "resolve",
    "tool_decision",
    "validate_rules",
]
