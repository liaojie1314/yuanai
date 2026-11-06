"""策略服务：层级合并（只紧不松）、版本钉住与数据分级执行。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun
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
        elif key == "trace_content_level":
            merged[key] = _rank_min_or_none(
                merged.get(key), value, {"none": 0, "metadata": 1, "full": 2}
            )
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

    无任何策略行时返回空规则与空来源版本集合。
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
            if validate_rules(version.rules or {}):
                raise ValueError("POLICY_RULES_INVALID")
            rules = merge_rules(rules, version.rules or {})
            versions[scope.value] = version.id
    return EffectivePolicy(rules=rules, source_version_ids=versions)


async def for_run(db: AsyncSession, run: AgentRun) -> EffectivePolicy:
    """严格消费已钉住的版本集合；旧 Run 首次执行时保存当前集合。"""
    if run.policy_version_ids is None:
        policy = await resolve(db, run.tenant_id, run.user_id, run.assistant_id)
        run.policy_version_ids = policy.source_version_ids
        await db.flush()
        return policy
    return await resolve_versions(
        db, run.policy_version_ids, run.tenant_id, run.user_id, run.assistant_id
    )


async def resolve_versions(
    db: AsyncSession,
    versions: dict[str, int],
    tenant_id: object | None,
    user_id: object | None,
    assistant_id: object | None = None,
) -> EffectivePolicy:
    """按归属和层级验证历史引用，缺失或越权引用一律拒绝。"""
    expected = {
        "platform": (None, None, None),
        "tenant": (tenant_id, None, None),
        "user": (tenant_id, user_id, None),
        "assistant": (tenant_id, user_id, assistant_id),
    }
    if not isinstance(versions, dict) or set(versions) - set(expected):
        raise ValueError("POLICY_VERSION_INVALID")
    rules: dict[str, Any] = {}
    for scope, keys in expected.items():
        if scope not in versions:
            continue
        version_id = versions[scope]
        if type(version_id) is not int or version_id <= 0:
            raise ValueError("POLICY_VERSION_INVALID")
        version = await db.get(PolicyVersion, version_id)
        if (
            version is None
            or version.scope != scope
            or (version.tenant_id, version.user_id, version.assistant_id) != keys
            or validate_rules(version.rules)
        ):
            raise ValueError("POLICY_VERSION_INVALID")
        rules = merge_rules(rules, version.rules)
    return EffectivePolicy(rules, dict(versions))


def tool_decision(
    spec: ToolSpec,
    policy: EffectivePolicy,
    arguments: dict[str, object] | None = None,
    execution_location: str | None = None,
) -> tuple[bool, str | None]:
    """依据生效策略检查工具白名单、数据分级和风险上限。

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
    regions = rules.get("allowed_data_regions")
    location = execution_location or spec.execution_location
    if regions is not None and "local" not in regions and location == "desktop":
        return False, "DATA_REGION_DENIED"
    if regions is not None and location == "mcp_remote":
        return False, "DATA_REGION_UNKNOWN"
    if regions is not None and location == "cloud" and "local" not in regions:
        return False, "DATA_REGION_DENIED"
    domains = rules.get("allowed_domains")
    if domains is not None and (spec.name == "web_search" or "browser" in spec.tags):
        return False, "DOMAIN_SCOPE_UNVERIFIABLE"
    pending: list[object] = [arguments or {}]
    while pending:
        candidate = pending.pop()
        if isinstance(candidate, dict):
            pending.extend(candidate.values())
        elif isinstance(candidate, list):
            pending.extend(candidate)
        elif isinstance(candidate, str) and candidate.startswith(("https://", "http://")):
            if not domain_allowed(urlsplit(candidate).hostname or "", policy):
                return False, "DOMAIN_DENIED"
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
    return url_host.rstrip(".").lower() in {host.rstrip(".").lower() for host in allowed}


def validate_rules(rules: dict[str, Any]) -> list[str]:
    """写入前的 rules 结构校验，返回错误清单（空 = 合法）。"""

    errors: list[str] = []
    for key in rules:
        if key not in RULE_KEYS:
            errors.append(f"未知策略键: {key}")
    for key in ("allowed_tools", "denied_tools", "allowed_domains", "allowed_data_regions"):
        value = rules.get(key)
        if value is not None and (
            not isinstance(value, list) or any(not isinstance(v, str) or not v for v in value)
        ):
            errors.append(f"{key} 必须是列表或 null")
    risk = rules.get("max_risk_without_approval")
    if risk is not None and (
        not isinstance(risk, str) or risk not in {r.value for r in RISK_ORDER}
    ):
        errors.append("max_risk_without_approval 非法")
    ceiling = rules.get("data_classification_ceiling")
    if ceiling is not None and ceiling not in DATA_CLASSIFICATION_LEVELS:
        errors.append("data_classification_ceiling 非法")
    groups = {
        "budgets": {"max_tokens_per_run", "max_cost_cny_per_run"},
        "limits": {"max_steps", "max_duration_seconds", "max_concurrency"},
        "retention": {"conversations_days", "tool_log_days", "artifact_days"},
    }
    # 约束与 Run 的 SmallInteger/Integer 和 Numeric(12, 6) 表示范围一致。
    maximums = {"max_steps": 32767, "max_cost_cny_per_run": Decimal("999999.999999")}
    for group, keys in groups.items():
        value = rules.get(group)
        if value is not None and not isinstance(value, dict):
            errors.append(f"{group} 必须是对象或 null")
        elif isinstance(value, dict):
            for key, number in value.items():
                if key not in keys:
                    errors.append(f"未知策略键: {group}.{key}")
                elif number is not None and (
                    type(number) not in (int, float)
                    or (type(number) is float and not math.isfinite(number))
                    or number < 0
                    or number > maximums.get(key, 2**31 - 1)
                    or (
                        key not in {"max_cost_cny_per_run", "max_duration_seconds"}
                        and type(number) is not int
                    )
                ):
                    errors.append(f"{group}.{key} 必须是非负有限数值")
    trace = rules.get("trace_content_level")
    if trace is not None and trace not in ("none", "metadata", "full"):
        errors.append("trace_content_level 非法")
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
