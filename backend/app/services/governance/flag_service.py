"""Feature flags 与 kill switch 的评估、写路径与安全事件服务。

评估语义（全部条件同时存在时 AND）：全局 enabled → 租户白名单 → 用户白名单 →
客户端版本 semver 区间 → 百分比分桶。缓存为进程内 30s TTL，叠加每次评估对
Redis 版本键 `gov:flags:version` 的比对（写路径 INCR），使 kill switch 变更
能在其他进程立即生效；Redis 不可用时重新读取数据库；紧急开关始终读取数据库最新值。
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
import uuid

from redis.exceptions import RedisError
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session
from sqlalchemy.util.concurrency import await_only

from app.core.redis import redis_client
from app.models.feature_flag import FeatureFlag
from app.models.safety_event import SafetyEvent, SafetySeverity
from app.models.user import User

# kill switch 约定的 key 前缀与全局暂停 key
TOOL_DISABLED_PREFIX = "tool."
MODEL_DISABLED_PREFIX = "model."
NODE_DISABLED_PREFIX = "node."
AGENT_PAUSED_KEY = "agent.paused"

# 版本键与缓存参数：评估路径每次 GET 一次版本键，写路径 INCR
VERSION_KEY = "gov:flags:version"
CACHE_TTL_SECONDS = 30.0
_REDIS_TIMEOUT_SECONDS = 0.5

# 进程内缓存：评估键 -> (结果, 过期时刻 monotonic)
_cache: dict[str, tuple[bool, float]] = {}
# 最近一次看到的 Redis 版本键值；None 表示尚未建立基线
_seen_version: str | None = None

_SEMVER_PATTERN = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?")
_COMPARATOR_PATTERN = re.compile(r"^(>=|<=|>|<|\^)?(.+)$")


def reset_cache() -> None:
    """清空进程内评估缓存与版本基线（测试与运维使用）。"""

    _cache.clear()
    global _seen_version
    _seen_version = None


def _parse_semver(version: str) -> tuple[int, int, int] | None:
    """把版本字符串解析为 (major, minor, patch)；无法解析返回 None。

    允许省略 minor/patch（按 0 处理）并忽略预发布后缀（如 `1.2.3-beta`）。
    """

    match = _SEMVER_PATTERN.match(version.strip())
    if match is None:
        return None
    major = int(match.group(1))
    minor = int(match.group(2) or 0)
    patch = int(match.group(3) or 0)
    return (major, minor, patch)


def _satisfies_comparator(comparator: str, target: str, version: tuple[int, int, int]) -> bool:
    """判断单个比较子是否命中；`^` 按 npm caret 语义处理。"""

    parsed = _parse_semver(target)
    if parsed is None:
        return False
    if comparator == ">=":
        return version >= parsed
    if comparator == "<=":
        return version <= parsed
    if comparator == ">":
        return version > parsed
    if comparator == "<":
        return version < parsed
    if comparator == "^":
        if parsed[0] > 0:
            upper = (parsed[0] + 1, 0, 0)
        elif parsed[1] > 0:
            upper = (0, parsed[1] + 1, 0)
        else:
            upper = (0, 0, parsed[2] + 1)
        return parsed <= version < upper
    return version == parsed


def match_semver(spec: str, version: str) -> bool:
    """判断客户端版本是否命中 semver 区间。

    spec 支持精确版本与 `>=`、`<=`、`>`、`<`、`^` 前缀；同一 spec 内以空白
    分隔的多条件必须同时满足（AND）。解析失败的版本或空 spec 一律不命中。
    """

    parsed = _parse_semver(version)
    if parsed is None or not spec.strip():
        return False
    for token in spec.split():
        match = _COMPARATOR_PATTERN.match(token)
        if match is None:
            return False
        comparator, target = match.group(1) or "", match.group(2)
        if not _satisfies_comparator(comparator, target, parsed):
            return False
    return True


def _json_list(value: object) -> list[str]:
    """把 flag 的 JSON 作用域列规整为字符串列表；null/非列表按空处理。"""

    if not isinstance(value, list):
        return []
    return [str(item) for item in value]


def _rollout_bucket(key: str, user_id: uuid.UUID) -> int:
    """计算用户在某个 flag 上的稳定分桶（sha1 前 100 桶）。"""

    digest = hashlib.sha1(f"{key}:{user_id}".encode()).hexdigest()
    return int(digest, 16) % 100


def _is_kill_switch(key: str) -> bool:
    """识别必须保守判定的执行暂停或禁用开关。"""
    return key == AGENT_PAUSED_KEY or key.endswith((".disabled", ".agent_paused"))


def _validate_version_target(key: str, versions: list[str] | None) -> None:
    """只允许有可信节点版本来源的紧急开关使用版本条件。"""
    if not versions or not _is_kill_switch(key):
        return
    if key.startswith(NODE_DISABLED_PREFIX) and key.endswith(".disabled"):
        return
    if key.startswith(TOOL_DISABLED_PREFIX) and key.endswith(".disabled"):
        from app.tools.builtin import build_phase6_registry
        from app.tools.contracts import ToolRegistrationError

        try:
            spec = build_phase6_registry().get_spec(
                key[len(TOOL_DISABLED_PREFIX) : -len(".disabled")]
            )
        except ToolRegistrationError as error:
            raise ValueError("FLAG_CLIENT_VERSION_UNSUPPORTED") from error
        if spec.execution_location == "desktop":
            return
    raise ValueError("FLAG_CLIENT_VERSION_UNSUPPORTED")


def _evaluate(flag: FeatureFlag, user: User | None, client_version: str | None) -> bool:
    """按作用域层级评估单个 flag；所有条件必须同时通过。"""

    if not flag.enabled:
        return False
    tenant_ids = _json_list(flag.tenant_ids)
    if tenant_ids and (
        user is None or user.tenant_id is None or str(user.tenant_id) not in tenant_ids
    ):
        return False
    user_ids = _json_list(flag.user_ids)
    if user_ids and (user is None or str(user.id) not in user_ids):
        return False
    specs = _json_list(flag.client_versions)
    if specs:
        if client_version is None or _parse_semver(client_version) is None:
            if not _is_kill_switch(flag.key):
                return False
        elif not any(match_semver(spec, client_version) for spec in specs):
            return False
    if flag.rollout_percent is not None:
        if user is None or _rollout_bucket(flag.key, user.id) >= flag.rollout_percent:
            return False
    return True


def _cache_key(key: str, user: User | None, client_version: str | None) -> str:
    """构造进程内缓存的评估键（key + 用户 + 客户端版本三维）。"""

    return "|".join((key, str(user.id) if user is not None else "-", client_version or "-"))


async def _redis_get_version() -> str | None:
    """读取版本键；Redis 不可用或超时时返回 None（由调用方降级）。

    RuntimeError 覆盖 redis 连接绑定的旧 event loop 已关闭等场景
    （连接池跨 loop 复用时由 redis-py 抛出），一并按不可用降级。
    """

    try:
        value = await asyncio.wait_for(
            redis_client.get(VERSION_KEY), timeout=_REDIS_TIMEOUT_SECONDS
        )
    except (RedisError, RuntimeError, OSError, TimeoutError):
        return None
    return str(value) if value is not None else None


async def _refresh_cache_version() -> None:
    """比对 Redis 版本键：版本变化（含他进程 INCR）即清空本地缓存。

    Redis 不可用时清空缓存，下次评估重新读取数据库。
    """

    global _seen_version
    current = await _redis_get_version()
    if current is None:
        _cache.clear()
    if current == _seen_version:
        return
    _cache.clear()
    _seen_version = current


async def _bump_version() -> None:
    """写路径失效：清本地缓存并 INCR Redis 版本键广播给其他进程。

    Redis 不可用时只清本地缓存（单机语义仍正确），不抛错。
    """

    global _seen_version
    _cache.clear()
    try:
        value = await asyncio.wait_for(
            redis_client.incr(VERSION_KEY), timeout=_REDIS_TIMEOUT_SECONDS
        )
    except (RedisError, RuntimeError, OSError, TimeoutError):
        _seen_version = None
        return
    _seen_version = str(value)


async def enabled(
    db: AsyncSession,
    key: str,
    user: User | None = None,
    client_version: str | None = None,
) -> bool:
    """评估 flag 是否对该用户/客户端版本开启（带两级缓存）。

    flag 行不存在视为关闭；评估结果按 30s TTL 缓存，且每次评估先比对
    Redis 版本键，他进程的写路径会使本进程缓存立即失效。
    """

    await _refresh_cache_version()
    cache_key = _cache_key(key, user, client_version)
    entry = _cache.get(cache_key)
    now = time.monotonic()
    sensitive = _is_kill_switch(key)
    if not sensitive and not db.info.get("flags_changed") and entry is not None and entry[1] > now:
        return entry[0]
    query_version = _seen_version
    flag = await db.scalar(
        select(FeatureFlag).where(FeatureFlag.key == key).execution_options(populate_existing=True)
    )
    result = _evaluate(flag, user, client_version) if flag is not None else False
    if not sensitive:
        await _refresh_cache_version()
    if (
        not sensitive
        and not db.info.get("flags_changed")
        and query_version is not None
        and query_version == _seen_version
    ):
        _cache[cache_key] = (result, now + CACHE_TTL_SECONDS)
    return result


async def is_tool_disabled(
    db: AsyncSession, tool_name: str, user: User | None, client_version: str | None = None
) -> bool:
    """判断工具是否被 kill switch 熔断（key=`tool.<name>.disabled`）。"""

    return await enabled(db, f"{TOOL_DISABLED_PREFIX}{tool_name}.disabled", user, client_version)


async def upsert_flag(
    db: AsyncSession,
    key: str,
    *,
    description: str | None = None,
    enabled: bool | None = None,
    rollout_percent: int | None = None,
    tenant_ids: list[str] | None = None,
    user_ids: list[str] | None = None,
    client_versions: list[str] | None = None,
    updated_by: str | None = None,
    clear_fields: frozenset[str] = frozenset(),
) -> FeatureFlag:
    """创建或更新 flag；写路径失效本地缓存并 INCR Redis 版本键。

    只 flush 不 commit，事务边界由调用方决定；未提供的字段保持原值。
    """

    nullable = {"rollout_percent", "tenant_ids", "user_ids", "client_versions"}
    if not clear_fields <= nullable:
        raise ValueError("FLAG_FIELD_NOT_NULLABLE")
    flag = await db.scalar(select(FeatureFlag).where(FeatureFlag.key == key))
    _validate_version_target(
        key,
        None
        if "client_versions" in clear_fields
        else client_versions
        if client_versions is not None
        else (flag.client_versions if flag else None),
    )
    if flag is None:
        flag = FeatureFlag(key=key, enabled=False)
        db.add(flag)
    if description is not None:
        flag.description = description
    if enabled is not None:
        flag.enabled = enabled
    if rollout_percent is not None:
        flag.rollout_percent = rollout_percent
    if tenant_ids is not None:
        flag.tenant_ids = tenant_ids
    if user_ids is not None:
        flag.user_ids = user_ids
    if client_versions is not None:
        flag.client_versions = client_versions
    for field in clear_fields:
        setattr(flag, field, None)
    if updated_by is not None:
        flag.updated_by = updated_by
    await db.flush()
    transaction = db.sync_session.get_nested_transaction() or db.sync_session.get_transaction()
    db.info.setdefault("flags_changed", set()).add(transaction)
    _cache.clear()
    return flag


async def record_safety_event(
    db: AsyncSession,
    *,
    kind: str,
    severity: SafetySeverity = SafetySeverity.info,
    user_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    subject_type: str | None = None,
    subject_id: str | None = None,
    detail: dict[str, object] | None = None,
) -> SafetyEvent:
    """落一条安全事件；只 flush 不 commit，事务边界由调用方决定。"""

    event = SafetyEvent(
        kind=kind,
        severity=severity,
        user_id=user_id,
        tenant_id=tenant_id,
        subject_type=subject_type,
        subject_id=subject_id,
        detail=detail if detail is not None else {},
    )
    db.add(event)
    await db.flush()
    return event


@event.listens_for(Session, "after_commit")
def _flags_committed(session: Session) -> None:
    """提交成功后再广播缓存版本，避免新版本搭配旧数据库值。"""
    if session.in_nested_transaction():
        return
    if session.info.pop("flags_changed", False):
        await_only(_bump_version())


@event.listens_for(Session, "after_rollback")
def _flags_rolled_back(session: Session) -> None:
    """回滚的开关更新不广播版本。"""
    nested = session.get_nested_transaction()
    if nested is None:
        session.info.pop("flags_changed", None)
    else:
        changed = session.info.get("flags_changed", set())
        changed.discard(nested)
    _cache.clear()


async def agent_paused(db: AsyncSession, user: User) -> bool:
    """在安全边界读取用户暂停状态及跨进程实时开关。"""
    paused = await db.scalar(select(User.agent_paused).where(User.id == user.id))
    return (
        bool(paused)
        or await enabled(db, AGENT_PAUSED_KEY, user)
        or await enabled(db, f"users.{user.id}.agent_paused", user)
    )


async def record_denial(
    db: AsyncSession,
    *,
    kind: str,
    user: User | None,
    subject_type: str,
    subject_id: str,
    code: str,
) -> None:
    """独立提交拒绝证据，外层 HTTP 或执行事务回滚不抹除安全事件。"""
    from app.core.metrics import (
        GOV_BUDGET_BLOCKS_TOTAL,
        GOV_KILL_SWITCH_ACTIONS_TOTAL,
        GOV_POLICY_DENIES_TOTAL,
    )
    from app.services.governance import audit_service

    async with async_sessionmaker(db.bind, expire_on_commit=False)() as evidence:
        await record_safety_event(
            evidence,
            kind=kind,
            severity=SafetySeverity.warning,
            user_id=user.id if user else None,
            tenant_id=user.tenant_id if user else None,
            subject_type=subject_type,
            subject_id=subject_id,
            detail={"code": code},
        )
        await evidence.commit()
    await audit_service.record_outside_transaction(
        db,
        action=f"governance.{kind}",
        actor=user,
        resource_type=subject_type,
        resource_id=subject_id,
        outcome="denied",
        detail={"code": code},
    )
    if kind == "kill_switch":
        GOV_KILL_SWITCH_ACTIONS_TOTAL.inc(target=subject_type)
    elif kind == "budget_exceeded":
        GOV_BUDGET_BLOCKS_TOTAL.inc(scope=code)
    else:
        GOV_POLICY_DENIES_TOTAL.inc(rule=code)
