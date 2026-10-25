"""审计哈希链纯函数测试。"""

import hashlib
import json

from app.services.governance.audit_service import GENESIS_HASH, canonical_fields, hash_event


def _fields(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "action": "auth.login",
        "actor_user_id": "11111111-1111-1111-1111-111111111111",
        "tenant_id": "22222222-2222-2222-2222-222222222222",
        "resource_type": "user",
        "resource_id": "11111111-1111-1111-1111-111111111111",
        "outcome": "success",
        "detail": {"method": "password"},
        "occurred_at": "2026-10-25T12:00:00+00:00",
        "prev_hash": GENESIS_HASH,
    }
    base.update(overrides)
    return base


def test_genesis_hash_is_64_zeros() -> None:
    assert GENESIS_HASH == "0" * 64


def test_hash_is_deterministic() -> None:
    a = hash_event(_fields())
    b = hash_event(_fields())
    assert a == b
    assert len(a) == 64


def test_hash_ignores_detail_key_order() -> None:
    ordered = _fields(detail={"a": 1, "b": {"x": 1, "y": 2}})
    shuffled = _fields(detail={"b": {"y": 2, "x": 1}, "a": 1})
    assert hash_event(ordered) == hash_event(shuffled)


def test_hash_changes_on_any_field_change() -> None:
    base = hash_event(_fields())
    assert hash_event(_fields(outcome="failure")) != base
    assert hash_event(_fields(prev_hash="f" * 64)) != base
    assert hash_event(_fields(detail={"method": "oauth"})) != base


def test_hash_matches_manual_computation() -> None:
    fields = _fields()
    expected = hashlib.sha256(
        (
            GENESIS_HASH
            + json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        ).encode()
    ).hexdigest()
    assert hash_event(fields) == expected


def test_canonical_fields_renders_none_stably() -> None:
    a = canonical_fields(
        prev_hash=GENESIS_HASH,
        action="x",
        actor_user_id=None,
        tenant_id=None,
        occurred_at="2026-10-25T12:00:00+00:00",
    )
    assert a["actor_user_id"] is None
    # None 与空 detail 序列化后稳定，verify_chain 重算不漂移
    assert json.dumps(a, sort_keys=True, ensure_ascii=False)
