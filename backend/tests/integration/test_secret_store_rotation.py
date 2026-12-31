"""主密钥过渡、原子重加密与运维命令的真实数据库回归。"""

import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, settings
from app.models.audit import AuditEvent
from app.models.tool_runtime import SecretRecord
from app.models.user import User
from app.services import secret_store
from app.services.governance import audit_service
from app.services.secret_store import DatabaseSecretStore, SecretStoreUnavailableError
from tests.conftest import TestSessionLocal

_OLD_KEY = "rotation-old-synthetic-key"
_NEW_KEY = "rotation-new-synthetic-key"


def _keys(monkeypatch: pytest.MonkeyPatch, current: str, previous: str = "") -> None:
    monkeypatch.setattr(settings, "secret_store_encryption_key", current)
    monkeypatch.setattr(settings, "secret_store_previous_encryption_key", previous)


async def _snapshot() -> dict[uuid.UUID, tuple[uuid.UUID, str]]:
    async with TestSessionLocal() as session:
        rows = await session.scalars(select(SecretRecord))
        return {row.id: (row.owner_id, row.ciphertext) for row in rows}


async def _audits() -> list[AuditEvent]:
    async with TestSessionLocal() as session:
        assert await audit_service.verify_chain(session)
        rows = await session.scalars(
            select(AuditEvent).where(AuditEvent.action == "secret.rotate").order_by(AuditEvent.id)
        )
        return list(rows)


async def test_transition_reads_old_ciphertext_and_writes_with_current_key(
    test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """通过实际环境配置切换后，旧引用仍可读且新增凭据只使用主钥。"""
    monkeypatch.setattr(settings, "secret_store_encryption_key", _OLD_KEY)
    store = DatabaseSecretStore(TestSessionLocal)
    old_ref = await store.put(test_user.id, "existing-credential")

    monkeypatch.setenv("SECRET_STORE_ENCRYPTION_KEY", _NEW_KEY)
    monkeypatch.setenv("SECRET_STORE_PREVIOUS_ENCRYPTION_KEY", _OLD_KEY)
    monkeypatch.setattr(secret_store, "settings", Settings(_env_file=None))

    assert await store.get(test_user.id, old_ref) == "existing-credential"
    new_ref = await store.put(test_user.id, "new-credential")
    monkeypatch.setenv("SECRET_STORE_PREVIOUS_ENCRYPTION_KEY", "")
    monkeypatch.setattr(secret_store, "settings", Settings(_env_file=None))
    assert await store.get(test_user.id, new_ref) == "new-credential"
    with pytest.raises(secret_store.SecretStoreUnavailableError):
        await store.get(test_user.id, old_ref)


async def test_rotation_preserves_references_owners_and_current_ciphertext(
    test_user: User, support_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """跨租户旧密文一并迁移，新密文不重写，退役旧钥后仍可使用原引用。"""
    store = DatabaseSecretStore(TestSessionLocal)
    _keys(monkeypatch, _OLD_KEY)
    first = await store.put(test_user.id, "first-credential")
    second = await store.put(support_user.id, "second-credential")
    _keys(monkeypatch, _NEW_KEY, _OLD_KEY)
    current = await store.put(test_user.id, "current-credential")
    before = await _snapshot()

    assert await store.rotate_key() == 2
    after = await _snapshot()
    assert {key: value[0] for key, value in after.items()} == {
        key: value[0] for key, value in before.items()
    }
    assert (
        after[uuid.UUID(current.rsplit("/", 1)[1])] == before[uuid.UUID(current.rsplit("/", 1)[1])]
    )
    assert sum(after[key][1] != value[1] for key, value in before.items()) == 2

    _keys(monkeypatch, _NEW_KEY)
    for user, reference, value in (
        (test_user, first, "first-credential"),
        (support_user, second, "second-credential"),
        (test_user, current, "current-credential"),
    ):
        assert await store.get(user.id, reference) == value
    with pytest.raises(SecretStoreUnavailableError):
        await store.get(support_user.id, first)
    _keys(monkeypatch, _OLD_KEY)
    for user, reference in ((test_user, first), (support_user, second), (test_user, current)):
        with pytest.raises(SecretStoreUnavailableError):
            await store.get(user.id, reference)

    audits = await _audits()
    assert len(audits) == 1
    assert audits[0].outcome == "success"
    assert audits[0].actor_role == "system"
    assert audits[0].resource_type == "secret_store"
    assert audits[0].detail == {"rotated": 2}


@pytest.mark.parametrize("fault", ["malformed", "swapped", "wrong_previous"])
async def test_rotation_rolls_back_all_ciphertexts_on_failure(
    test_user: User, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    """后续坏密文或错误密钥不能留下部分轮换，失败审计不含凭据。"""
    _keys(monkeypatch, _OLD_KEY)
    store = DatabaseSecretStore(TestSessionLocal)
    for value in ("credential-one", "credential-two", "credential-three"):
        await store.put(test_user.id, value)
    async with TestSessionLocal.begin() as session:
        rows = list(await session.scalars(select(SecretRecord).order_by(SecretRecord.id)))
        if fault == "malformed":
            rows[-1].ciphertext = "invalid-ciphertext"
        elif fault == "swapped":
            rows[-1].ciphertext = rows[0].ciphertext
    before = await _snapshot()
    _keys(monkeypatch, _NEW_KEY, "wrong-key" if fault == "wrong_previous" else _OLD_KEY)

    with pytest.raises(SecretStoreUnavailableError, match="SECRET_ROTATION_CIPHERTEXT_INVALID"):
        await store.rotate_key()
    assert await _snapshot() == before
    audits = await _audits()
    assert len(audits) == 1
    assert audits[0].outcome == "failure"
    assert audits[0].detail == {
        "rotated": 0,
        "error_code": "SECRET_ROTATION_CIPHERTEXT_INVALID",
    }


@pytest.mark.parametrize("current,previous", [("", _OLD_KEY), (_NEW_KEY, ""), (_OLD_KEY, _OLD_KEY)])
async def test_rotation_rejects_missing_or_identical_keys(
    test_user: User, monkeypatch: pytest.MonkeyPatch, current: str, previous: str
) -> None:
    """两把不同的密钥是轮换前提，配置失败不得改写已有记录。"""
    _keys(monkeypatch, _OLD_KEY)
    store = DatabaseSecretStore(TestSessionLocal)
    await store.put(test_user.id, "preserved-credential")
    before = await _snapshot()
    _keys(monkeypatch, current, previous)
    with pytest.raises(SecretStoreUnavailableError, match="SECRET_ROTATION_KEYS_INVALID"):
        await store.rotate_key()
    assert await _snapshot() == before
    assert (await _audits())[0].detail == {
        "rotated": 0,
        "error_code": "SECRET_ROTATION_KEYS_INVALID",
    }


async def test_previous_key_cannot_replace_missing_primary_key(
    test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """前钥只能辅助读取，主钥缺失时不能静默退回旧钥读写。"""
    _keys(monkeypatch, _OLD_KEY)
    store = DatabaseSecretStore(TestSessionLocal)
    reference = await store.put(test_user.id, "preserved-credential")
    _keys(monkeypatch, "", _OLD_KEY)
    with pytest.raises(SecretStoreUnavailableError):
        await store.get(test_user.id, reference)
    with pytest.raises(SecretStoreUnavailableError):
        await store.put(test_user.id, "new-credential")


async def test_success_audit_failure_rolls_back_rotation(
    test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """成功审计写不进去时，密文更新必须随事务回滚。"""
    _keys(monkeypatch, _OLD_KEY)
    store = DatabaseSecretStore(TestSessionLocal)
    await store.put(test_user.id, "preserved-credential")
    before = await _snapshot()
    _keys(monkeypatch, _NEW_KEY, _OLD_KEY)
    record = audit_service.record

    async def reject_success(db: AsyncSession, **kwargs) -> None:
        if kwargs.get("outcome", "success") == "success":
            raise SQLAlchemyError("synthetic-audit-failure")
        await record(db, **kwargs)

    monkeypatch.setattr(audit_service, "record", reject_success)
    with pytest.raises(SecretStoreUnavailableError, match="SECRET_ROTATION_DATABASE_ERROR"):
        await store.rotate_key()
    assert await _snapshot() == before
    assert (await _audits())[0].outcome == "failure"


async def test_concurrent_rotations_are_idempotent(
    test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """并行命令串行落库，重复执行不再改写已使用主钥的密文。"""
    _keys(monkeypatch, _OLD_KEY)
    store = DatabaseSecretStore(TestSessionLocal)
    reference = await store.put(test_user.id, "preserved-credential")
    _keys(monkeypatch, _NEW_KEY, _OLD_KEY)
    assert sorted(await asyncio.gather(store.rotate_key(), store.rotate_key())) == [0, 1]
    before = await _snapshot()
    assert await store.rotate_key() == 0
    assert await _snapshot() == before
    _keys(monkeypatch, _NEW_KEY)
    assert await store.get(test_user.id, reference) == "preserved-credential"
    assert [event.detail for event in await _audits()] == [
        {"rotated": 1},
        {"rotated": 0},
        {"rotated": 0},
    ]


async def test_rotation_serializes_writers_without_blocking_readers(
    test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """普通读取在过渡窗口可用，新增凭据等轮换提交后再写入主钥密文。"""
    _keys(monkeypatch, _OLD_KEY)
    store = DatabaseSecretStore(TestSessionLocal)
    reference = await store.put(test_user.id, "existing-credential")
    _keys(monkeypatch, _NEW_KEY, _OLD_KEY)
    entered, release = asyncio.Event(), asyncio.Event()
    record = audit_service.record

    async def pause_success(db: AsyncSession, **kwargs) -> None:
        entered.set()
        await release.wait()
        await record(db, **kwargs)

    monkeypatch.setattr(audit_service, "record", pause_success)
    rotation = asyncio.create_task(store.rotate_key())
    writer: asyncio.Task[str] | None = None
    try:
        await asyncio.wait_for(entered.wait(), 3)
        assert await store.get(test_user.id, reference) == "existing-credential"
        writer = asyncio.create_task(store.put(test_user.id, "concurrent-credential"))
        async with asyncio.timeout(3), TestSessionLocal() as session:
            while not await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks "
                    "WHERE relation = 'secret_records'::regclass "
                    "AND mode = 'RowExclusiveLock' AND NOT granted)"
                )
            ):
                await asyncio.sleep(0.01)
        assert not writer.done()
    finally:
        release.set()
        await rotation
        if writer is not None:
            await writer
    assert writer is not None
    _keys(monkeypatch, _NEW_KEY)
    assert await store.get(test_user.id, reference) == "existing-credential"
    assert await store.get(test_user.id, writer.result()) == "concurrent-credential"


async def _command(*arguments: str, **overrides: str) -> tuple[int, str, str]:
    env = {
        **os.environ,
        "SECRET_STORE_ENCRYPTION_KEY": _NEW_KEY,
        "SECRET_STORE_PREVIOUS_ENCRYPTION_KEY": _OLD_KEY,
        "DEBUG": "true",
        **overrides,
    }
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "app.commands.rotate_secret_key",
        *arguments,
        cwd=Path(__file__).resolve().parents[2],
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 15)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    assert process.returncode is not None
    return process.returncode, stdout.decode(), stderr.decode()


async def test_management_command_rotates_and_reports_only_counts(
    test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真实独立管理进程可重加密，调试部署也不把 SQL 参数或凭据写到输出。"""
    _keys(monkeypatch, _OLD_KEY)
    store = DatabaseSecretStore(TestSessionLocal)
    reference = await store.put(test_user.id, "private-synthetic-credential")
    code, output, errors = await _command()
    assert code == 0
    assert json.loads(output) == {"status": "success", "rotated": 1}
    assert errors == ""
    _keys(monkeypatch, _NEW_KEY)
    assert await store.get(test_user.id, reference) == "private-synthetic-credential"
    assert len(await _audits()) == 1


@pytest.mark.parametrize("fault", ["arguments", "configuration", "decryption"])
async def test_management_command_rejects_unsafe_or_invalid_requests_without_leaking(
    test_user: User, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    """参数、配置和解密失败都非零退出，原密文保留且输出不带输入值。"""
    _keys(monkeypatch, _OLD_KEY)
    store = DatabaseSecretStore(TestSessionLocal)
    await store.put(test_user.id, "private-synthetic-credential")
    before = await _snapshot()
    if fault == "arguments":
        code, output, errors = await _command("--key", "private-key-argument")
    elif fault == "configuration":
        code, output, errors = await _command(DATABASE_URL="private-invalid-database-url")
    else:
        code, output, errors = await _command(SECRET_STORE_PREVIOUS_ENCRYPTION_KEY="wrong-key")
    assert code != 0
    assert json.loads(output)["status"] == "failed"
    assert errors == ""
    assert await _snapshot() == before
    for private in (_OLD_KEY, _NEW_KEY, "private-", "wrong-key"):
        assert private not in output + errors
