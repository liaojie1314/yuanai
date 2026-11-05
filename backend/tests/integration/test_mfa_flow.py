"""TOTP MFA 全流程：绑定、两步登录、防重放、恢复码、管理员强制。"""

from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.services.governance import mfa_service


class _FakeRedis:
    """带状态的防重放存储替身。"""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def eval(self, script: str, count: int, key: str, value: int | None = None) -> int:
        """单个事件循环步骤内原子比较并推进时间片。"""
        if "INCR" in script:
            attempts = int(self.values.get(key, "0")) + 1
            self.values[key] = str(attempts)
            return attempts
        assert value is not None
        if key in self.values and int(self.values[key]) >= value:
            return 0
        self.values[key] = str(value)
        return 1

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def set(self, key: str, value: object) -> None:
        self.values[key] = str(value)


_MFA_TEST_KEY = "test-secret-store-key-for-mfa-only"


@pytest.fixture(autouse=True)
def mfa_secret_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试主密钥 + 把密文库指到测试库（默认 factory 连的是开发库，会跨 loop 复用连接）。"""

    from app.core.config import settings
    from app.services.secret_store import DatabaseSecretStore, TenantSecretStore
    from tests.conftest import TestSessionLocal

    monkeypatch.setattr(settings, "secret_store_encryption_key", _MFA_TEST_KEY)

    async def _test_store(user: object) -> TenantSecretStore:
        return TenantSecretStore(
            database_store=DatabaseSecretStore(session_factory=TestSessionLocal)
        )

    monkeypatch.setattr(mfa_service, "_store", _test_store)


@pytest.fixture
def mfa_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    fake = _FakeRedis()
    monkeypatch.setattr(mfa_service, "redis_client", fake)
    return fake


async def _enroll(client: AsyncClient, headers: dict[str, str]) -> tuple[str, list[str]]:
    setup = await client.post("/api/v1/auth/mfa/setup", headers=headers)
    assert setup.status_code == 200, setup.text
    # setup 返回 otpauth URI；从 URI 提取 secret（不落库明文的另一面：客户端自持）
    uri = setup.json()["otpauthUri"]
    secret = uri.split("secret=")[1].split("&")[0]
    code = pyotp.TOTP(secret).now()
    enabled = await client.post(
        "/api/v1/auth/mfa/verify",
        headers=headers,
        json={"mfaToken": "unused", "code": code},
    )
    assert enabled.status_code == 200, enabled.text
    headers["Authorization"] = f"Bearer {enabled.json()['auth']['access_token']}"
    return secret, enabled.json()["recoveryCodes"]


async def test_enroll_then_two_step_login(
    client: AsyncClient, db: AsyncSession, test_user: User, mfa_redis: _FakeRedis
) -> None:
    secret, recovery = await _enroll(client, await _headers(db, test_user, client))
    assert len(recovery) == 10
    await db.refresh(test_user)
    assert test_user.mfa_enabled is True
    assert test_user.mfa_secret_ref  # 库里只有密文引用

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": test_user.email, "password": "Test1234!"},
    )
    assert login.status_code == 200
    body = login.json()
    assert body.get("mfaRequired") is True
    assert "access_token" not in body

    challenge = await client.post(
        "/api/v1/auth/mfa/challenge",
        json={
            "mfaToken": body["mfaToken"],
            "code": pyotp.TOTP(secret).at(datetime.now(UTC) + timedelta(seconds=30)),
        },
    )
    assert challenge.status_code == 200, challenge.text
    assert "access_token" in challenge.json()


async def test_replay_same_code_rejected(
    client: AsyncClient, db: AsyncSession, test_user: User, mfa_redis: _FakeRedis
) -> None:
    secret, _ = await _enroll(client, await _headers(db, test_user, client))
    login = await client.post(
        "/api/v1/auth/login", json={"email": test_user.email, "password": "Test1234!"}
    )
    token = login.json()["mfaToken"]
    code = pyotp.TOTP(secret).at(datetime.now(UTC) + timedelta(seconds=30))
    first = await client.post("/api/v1/auth/mfa/challenge", json={"mfaToken": token, "code": code})
    assert first.status_code == 200

    login2 = await client.post(
        "/api/v1/auth/login", json={"email": test_user.email, "password": "Test1234!"}
    )
    second = await client.post(
        "/api/v1/auth/mfa/challenge",
        json={"mfaToken": login2.json()["mfaToken"], "code": code},
    )
    assert second.status_code == 401
    assert second.json()["detail"]["code"] == "MFA_REPLAY"


async def test_recovery_code_single_use(
    client: AsyncClient, db: AsyncSession, test_user: User, mfa_redis: _FakeRedis
) -> None:
    _, recovery = await _enroll(client, await _headers(db, test_user, client))
    code = recovery[0]

    login = await client.post(
        "/api/v1/auth/login", json={"email": test_user.email, "password": "Test1234!"}
    )
    first = await client.post(
        "/api/v1/auth/mfa/challenge", json={"mfaToken": login.json()["mfaToken"], "code": code}
    )
    assert first.status_code == 200, first.text

    login2 = await client.post(
        "/api/v1/auth/login", json={"email": test_user.email, "password": "Test1234!"}
    )
    second = await client.post(
        "/api/v1/auth/mfa/challenge", json={"mfaToken": login2.json()["mfaToken"], "code": code}
    )
    assert second.status_code == 401


async def test_admin_without_mfa_blocked_until_enrolled(
    client: AsyncClient,
    db: AsyncSession,
    admin_user: User,
    admin_auth_headers: dict[str, str],
    mfa_redis: _FakeRedis,
) -> None:
    admin_user.mfa_enabled = False
    await db.commit()
    blocked = await client.get("/api/v1/auth/me", headers=admin_auth_headers)
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "MFA_ENROLLMENT_REQUIRED"

    login = await client.post(
        "/api/v1/auth/login", json={"email": admin_user.email, "password": "Test1234!"}
    )
    headers = {"Authorization": f"Bearer {login.json()['mfaToken']}"}
    await _enroll(client, headers)
    stale = await client.get("/api/v1/auth/me", headers=admin_auth_headers)
    assert stale.status_code == 401
    ok = await client.get("/api/v1/auth/me", headers=headers)
    assert ok.status_code == 200


async def test_admin_login_requires_two_step_after_enroll(
    client: AsyncClient,
    db: AsyncSession,
    admin_user: User,
    admin_auth_headers: dict[str, str],
    mfa_redis: _FakeRedis,
) -> None:
    admin_user.mfa_enabled = False
    admin_user.mfa_secret_ref = None
    await db.commit()
    login = await client.post(
        "/api/v1/auth/login", json={"email": admin_user.email, "password": "Test1234!"}
    )
    headers = {"Authorization": f"Bearer {login.json()['mfaToken']}"}
    secret, _ = await _enroll(client, headers)
    login = await client.post(
        "/api/v1/auth/login", json={"email": admin_user.email, "password": "Test1234!"}
    )
    body = login.json()
    assert body.get("mfaRequired") is True
    challenge = await client.post(
        "/api/v1/auth/mfa/challenge",
        json={
            "mfaToken": body["mfaToken"],
            "code": pyotp.TOTP(secret).at(datetime.now(UTC) + timedelta(seconds=30)),
        },
    )
    assert challenge.status_code == 200


async def _headers(db: AsyncSession, user: User, client: AsyncClient) -> dict[str, str]:
    from app.core.security import create_access_token

    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


async def test_wrong_totp_rejected(
    client: AsyncClient, db: AsyncSession, test_user: User, mfa_redis: _FakeRedis
) -> None:
    await _enroll(client, await _headers(db, test_user, client))
    login = await client.post(
        "/api/v1/auth/login", json={"email": test_user.email, "password": "Test1234!"}
    )
    bad = await client.post(
        "/api/v1/auth/mfa/challenge",
        json={"mfaToken": login.json()["mfaToken"], "code": "000000"},
    )
    assert bad.status_code == 401
    assert bad.json()["detail"]["code"] == "MFA_CODE_INVALID"
