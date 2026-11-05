"""真实数据库与 Redis 下的 MFA 认证边界和并发回归。"""

import asyncio
import time
import uuid
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock

import pyotp
import pytest
from httpx import AsyncClient
from jose import jwt
from redis.asyncio import Redis
from redis.exceptions import ConnectionError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import decode_token
from app.models.audit import AuditEvent
from app.models.user import User
from app.services import auth_service
from app.services.governance import mfa_service
from app.services.secret_store import DatabaseSecretStore, TenantSecretStore
from tests.conftest import TestSessionLocal


@pytest.fixture(autouse=True)
async def mfa_runtime(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[Redis, None]:
    """使用真实 Redis 的独占前缀，密文写入本进程测试库。"""
    monkeypatch.setattr(settings, "secret_store_encryption_key", "mfa-boundary-test-key")
    prefix = f"test:mfa:{uuid.uuid4()}:"
    monkeypatch.setattr(mfa_service, "_REPLAY_KEY", prefix + "{user_id}:counter")
    cache = Redis.from_url(settings.redis_url, decode_responses=True)
    monkeypatch.setattr(mfa_service, "redis_client", cache)

    async def store(_user: User) -> TenantSecretStore:
        return TenantSecretStore(DatabaseSecretStore(TestSessionLocal))

    monkeypatch.setattr(mfa_service, "_store", store)
    yield cache
    keys = [key async for key in cache.scan_iter(match=prefix + "*")]
    if keys:
        await cache.delete(*keys)
    await cache.aclose()


async def enroll(db: AsyncSession, user: User) -> tuple[str, list[str]]:
    """建立真实密文绑定，返回测试内存中的密钥与恢复码。"""
    secret, _ = await mfa_service.begin_enrollment(db, user)
    codes = await mfa_service.verify_and_enable(db, user, pyotp.TOTP(secret).at(time.time()))
    return secret, codes


async def test_enabled_binding_cannot_be_replaced(db: AsyncSession, test_user: User) -> None:
    await enroll(db, test_user)
    old_ref = test_user.mfa_secret_ref
    with pytest.raises(mfa_service.MfaError) as error:
        await mfa_service.begin_enrollment(db, test_user)
    assert error.value.code == "MFA_ALREADY_ENABLED"
    await db.refresh(test_user)
    assert test_user.mfa_secret_ref == old_ref


async def test_enable_cannot_reissue_recovery_codes(db: AsyncSession, test_user: User) -> None:
    secret, _ = await enroll(db, test_user)
    with pytest.raises(mfa_service.MfaError) as error:
        await mfa_service.verify_and_enable(db, test_user, pyotp.TOTP(secret).now())
    assert error.value.code == "MFA_ALREADY_ENABLED"


async def test_redis_consumes_counter_atomically(test_user: User) -> None:
    accepted = await asyncio.gather(
        mfa_service._consume_timestep(test_user, 1234),
        mfa_service._consume_timestep(test_user, 1234),
    )
    assert sorted(accepted) == [False, True]


async def test_future_window_code_cannot_replay_across_boundary(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret, _ = await enroll(db, test_user)
    now = time.time()
    next_step = int(now // 30) + 1
    code = pyotp.TOTP(secret).at(next_step * 30)
    monkeypatch.setattr(mfa_service.time, "time", lambda: now)
    await mfa_service.challenge(db, test_user, code)
    monkeypatch.setattr(mfa_service.time, "time", lambda: next_step * 30 + 1)
    with pytest.raises(mfa_service.MfaError) as error:
        await mfa_service.challenge(db, test_user, code)
    assert error.value.code == "MFA_REPLAY"


async def test_replay_guard_failure_is_closed(
    test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    unavailable = AsyncMock()
    unavailable.get.side_effect = ConnectionError("offline")
    unavailable.eval.side_effect = ConnectionError("offline")
    monkeypatch.setattr(mfa_service, "redis_client", unavailable)
    with pytest.raises(mfa_service.MfaError) as error:
        await mfa_service._consume_timestep(test_user, 1234)
    assert error.value.code == "MFA_GUARD_UNAVAILABLE"


async def test_recovery_code_concurrent_consumption_is_single_use(
    db: AsyncSession, test_user: User
) -> None:
    _, codes = await enroll(db, test_user)
    user_id = test_user.id

    async def consume() -> bool:
        async with TestSessionLocal() as session:
            user = await session.get(User, user_id)
            assert user is not None
            try:
                await mfa_service.challenge(session, user, codes[0])
            except mfa_service.MfaError:
                return False
            await session.commit()
            return True

    assert sorted(await asyncio.gather(consume(), consume())) == [False, True]


async def test_admin_login_only_issues_enrollment_token(
    client: AsyncClient, db: AsyncSession, test_user: User
) -> None:
    test_user.role = "operator"
    await db.commit()
    response = await client.post(
        "/api/v1/auth/login", json={"email": test_user.email, "password": "Test1234!"}
    )
    body = response.json()
    assert body.get("mfaRequired") is True
    assert body["enrollmentRequired"] is True
    assert "access_token" not in body and "refresh_token" not in body
    token = body["mfaToken"]
    assert decode_token(token)["type"] == "mfa_enrollment"
    blocked = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert blocked.status_code == 401
    setup = await client.post(
        "/api/v1/auth/mfa/setup", headers={"Authorization": f"Bearer {token}"}
    )
    assert setup.status_code == 200
    enabled = await client.post(
        "/api/v1/auth/mfa/verify",
        headers={"Authorization": f"Bearer {token}"},
        json={"code": pyotp.TOTP(setup.json()["secret"]).now()},
    )
    assert enabled.status_code == 200, enabled.text
    assert len(enabled.json()["recoveryCodes"]) == 10
    session = enabled.json()["auth"]
    assert decode_token(session["access_token"]).get("mfa")


async def test_whitelist_applies_before_mfa_decision(
    client: AsyncClient, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "platform_admin_user_ids", str(test_user.id))
    response = await client.post(
        "/api/v1/auth/login", json={"email": test_user.email, "password": "Test1234!"}
    )
    assert response.json().get("enrollmentRequired") is True


async def test_old_sessions_cannot_bypass_new_admin_mfa(
    client: AsyncClient, db: AsyncSession, test_user: User
) -> None:
    prior = await client.post(
        "/api/v1/auth/login", json={"email": test_user.email, "password": "Test1234!"}
    )
    body = prior.json()
    test_user.role = "operator"
    await db.commit()
    for response in (
        await client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}
        ),
        await client.post("/api/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}),
    ):
        assert response.status_code in {401, 403}
        assert response.json()["detail"]["code"] == "MFA_ENROLLMENT_REQUIRED"


@pytest.mark.parametrize("entry", ["github", "google", "native", "qr"])
async def test_unified_token_exit_requires_mfa(
    db: AsyncSession, test_user: User, entry: str
) -> None:
    await enroll(db, test_user)
    response = await auth_service.build_auth_response(test_user, db, audit_action=f"auth.{entry}")
    body = response.model_dump(by_alias=True)
    assert body.get("mfaRequired") is True
    assert "access_token" not in body


@pytest.mark.parametrize("entry", ["password", "unified", "refresh"])
async def test_inactive_users_never_receive_token(
    client: AsyncClient, db: AsyncSession, test_user: User, entry: str
) -> None:
    prior = await client.post(
        "/api/v1/auth/login", json={"email": test_user.email, "password": "Test1234!"}
    )
    test_user.is_active = False
    await db.commit()
    if entry == "unified":
        with pytest.raises(ValueError):
            await auth_service.build_auth_response(test_user, db)
    else:
        path, body = (
            ("/api/v1/auth/login", {"email": test_user.email, "password": "Test1234!"})
            if entry == "password"
            else ("/api/v1/auth/refresh", {"refresh_token": prior.json()["refresh_token"]})
        )
        response = await client.post(path, json=body)
        assert response.status_code == 401
        assert response.json()["detail"]["code"] == "AUTH_ACCOUNT_DISABLED"


@pytest.mark.parametrize(
    "claims",
    [
        {"type": "mfa", "sub": "invalid"},
        {"type": "mfa"},
        {"type": "mfa", "sub": str(uuid.uuid4()), "exp": 1},
    ],
)
async def test_malformed_mfa_token_returns_structured_error(
    client: AsyncClient, claims: dict[str, object]
) -> None:
    token = jwt.encode(claims, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    response = await client.post(
        "/api/v1/auth/mfa/challenge", json={"mfaToken": token, "code": "123456"}
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "MFA_TOKEN_INVALID"


async def test_strict_totp_does_not_accept_recovery(db: AsyncSession, test_user: User) -> None:
    _, codes = await enroll(db, test_user)
    with pytest.raises(mfa_service.MfaError):
        await mfa_service.verify_totp(db, test_user, codes[0])
    await mfa_service.challenge(db, test_user, codes[0])


async def test_mfa_rejection_audit_survives_caller_rollback(
    db: AsyncSession, test_user: User
) -> None:
    await enroll(db, test_user)
    with pytest.raises(mfa_service.MfaError):
        await mfa_service.challenge(db, test_user, "invalid-code")
    await db.rollback()
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "auth.mfa.challenge", AuditEvent.outcome == "failure"
        )
    )
    assert event is not None
    assert "invalid-code" not in str(event.detail)


async def test_mfa_proof_survives_refresh_without_secret_reference(
    client: AsyncClient, db: AsyncSession, test_user: User
) -> None:
    """完成 MFA 后刷新保留摘要证明，JWT 不暴露密文引用。"""
    _, codes = await enroll(db, test_user)
    pending = await client.post(
        "/api/v1/auth/login", json={"email": test_user.email, "password": "Test1234!"}
    )
    completed = await client.post(
        "/api/v1/auth/mfa/challenge",
        json={"mfaToken": pending.json()["mfaToken"], "code": codes[0]},
    )
    assert completed.status_code == 200, completed.text
    session = completed.json()
    access = decode_token(session["access_token"])
    refresh = decode_token(session["refresh_token"])
    assert access["mfa"] == refresh["mfa"]
    assert access["mfa"] != test_user.mfa_secret_ref
    refreshed = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": session["refresh_token"]}
    )
    assert refreshed.status_code == 200, refreshed.text
    claims = decode_token(refreshed.json()["access_token"])
    assert claims["mfa"] == access["mfa"]
    assert claims["session_issued_at"] == refresh["session_issued_at"]
    me = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {refreshed.json()['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["mfaEnabled"] is True
    assert me.json()["role"] == "user"


@pytest.mark.parametrize("provider", ["github", "google"])
async def test_oauth_http_callback_returns_mfa_challenge(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
) -> None:
    """真实回调路由与认证服务契约一致，外部身份来源由替身提供。"""
    from urllib.parse import parse_qs, urlparse

    from app.services import oauth_service

    await enroll(db, test_user)
    monkeypatch.setattr(oauth_service, "_ensure_configured", lambda _provider: None)
    monkeypatch.setattr(oauth_service, "_verify_state", AsyncMock(return_value="web"))
    exchange_name = (
        "_exchange_code_for_token" if provider == "github" else "_exchange_google_code_for_token"
    )
    profile_name = "_fetch_github_profile" if provider == "github" else "_fetch_google_profile"
    monkeypatch.setattr(oauth_service, exchange_name, AsyncMock(return_value="provider-token"))
    monkeypatch.setattr(
        oauth_service,
        profile_name,
        AsyncMock(
            return_value={
                "provider_id": "1234",
                "email": test_user.email,
                "login": test_user.username,
                "avatar_url": "",
            }
        ),
    )
    response = await client.get(
        f"/api/v1/auth/{provider}/callback",
        params={"code": "code", "state": "state"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert "mfa_token" in query
    assert "access_token" not in query and "refresh_token" not in query


async def test_google_native_http_returns_mfa_challenge(
    client: AsyncClient, db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """原生 Google 身份也经同一 MFA 边界。"""
    from app.services import oauth_service

    await enroll(db, test_user)
    monkeypatch.setattr(
        oauth_service,
        "verify_google_id_token",
        AsyncMock(
            return_value={
                "sub": "google-user",
                "email": test_user.email,
                "email_verified": True,
                "name": test_user.username,
            }
        ),
    )
    response = await client.post("/api/v1/auth/google/native", json={"idToken": "a.b.c"})
    assert response.status_code == 200
    assert response.json()["mfaRequired"] is True
    assert "access_token" not in response.json()


@pytest.mark.parametrize("inactive", [False, True])
async def test_qr_http_exchange_rechecks_current_mfa_and_activity(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    auth_headers: dict[str, str],
    inactive: bool,
) -> None:
    """扫码批准后再启用 MFA 或停用账户，兑换端仍按当前状态拒绝绕过。"""
    created = await client.post(
        "/api/v1/auth/qr-login/challenges", json={"targetPlatform": "web", "deviceName": "test"}
    )
    challenge = created.json()
    approved = await client.post(
        f"/api/v1/auth/qr-login/challenges/{challenge['challenge']}/approve", headers=auth_headers
    )
    assert approved.status_code == 204, approved.text
    await enroll(db, test_user)
    if inactive:
        test_user.is_active = False
        await db.commit()
    status = await client.get(
        f"/api/v1/auth/qr-login/challenges/{challenge['challenge']}/status",
        headers={"X-QR-Poll-Secret": challenge["pollSecret"]},
    )
    exchanged = await client.post(
        "/api/v1/auth/qr-login/exchange",
        json={
            "challenge": challenge["challenge"],
            "pollSecret": challenge["pollSecret"],
            "authorizationCode": status.json()["authorizationCode"],
        },
    )
    if inactive:
        assert exchanged.status_code == 401
        assert exchanged.json()["detail"]["code"] == "AUTH_ACCOUNT_DISABLED"
    else:
        assert exchanged.status_code == 200
        assert exchanged.json()["mfaRequired"] is True
        assert "access_token" not in exchanged.json()


async def test_disable_requires_fresh_totp_and_admin_cannot_disable(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """恢复码和已用首码不能禁用，管理员始终保留绑定。"""
    now = time.time()
    monkeypatch.setattr(mfa_service.time, "time", lambda: now)
    secret, codes = await enroll(db, test_user)
    with pytest.raises(mfa_service.MfaError) as recovery:
        await mfa_service.disable(db, test_user, codes[0])
    assert recovery.value.code == "MFA_CODE_INVALID"
    with pytest.raises(mfa_service.MfaError) as replay:
        await mfa_service.disable(db, test_user, pyotp.TOTP(secret).at(now))
    assert replay.value.code == "MFA_REPLAY"
    test_user.role = "security_admin"
    await db.commit()
    with pytest.raises(mfa_service.MfaError) as required:
        await mfa_service.disable(db, test_user, pyotp.TOTP(secret).at(time.time() + 30))
    assert required.value.code == "MFA_REQUIRED"
    assert test_user.mfa_enabled is True


async def test_secret_write_failure_preserves_recovery_reference(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """替换密文写失败时旧引用与恢复码保持可用。"""
    from app.services.secret_store import SecretStoreUnavailableError

    _, codes = await enroll(db, test_user)
    original = test_user.mfa_recovery_ref
    real_store = await mfa_service._store(test_user)
    failed_store = AsyncMock(wraps=real_store)
    failed_store.put.side_effect = SecretStoreUnavailableError("unavailable")
    monkeypatch.setattr(mfa_service, "_store", AsyncMock(return_value=failed_store))
    with pytest.raises(mfa_service.MfaError) as failed:
        await mfa_service.challenge(db, test_user, codes[0])
    assert failed.value.code == "MFA_SECRET_UNAVAILABLE"
    await db.refresh(test_user)
    assert test_user.mfa_recovery_ref == original
    failed_store.delete.assert_not_called()
    monkeypatch.setattr(mfa_service, "_store", AsyncMock(return_value=real_store))
    await mfa_service.challenge(db, test_user, codes[0])


@pytest.mark.parametrize("token", ["garbage", "", "a.b.c"])
async def test_invalid_refresh_returns_structured_error(client: AsyncClient, token: str) -> None:
    response = await client.post("/api/v1/auth/refresh", json={"refresh_token": token})
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "AUTH_TOKEN_INVALID"


async def test_mfa_attempt_limit_cannot_reset_with_new_token(
    client: AsyncClient, db: AsyncSession, test_user: User
) -> None:
    """反复换质询令牌仍共享用户登录质询的稳定尝试限额。"""
    from app.core.security import create_mfa_token, mfa_binding

    await enroll(db, test_user)
    for _ in range(10):
        token = create_mfa_token(str(test_user.id), mfa=mfa_binding(test_user.mfa_secret_ref or ""))
        response = await client.post(
            "/api/v1/auth/mfa/challenge", json={"mfaToken": token, "code": "000000"}
        )
        assert response.status_code == 401
    token = create_mfa_token(str(test_user.id), mfa=mfa_binding(test_user.mfa_secret_ref or ""))
    limited = await client.post(
        "/api/v1/auth/mfa/challenge", json={"mfaToken": token, "code": "000000"}
    )
    assert limited.status_code == 429
    assert limited.json()["detail"]["code"] == "MFA_THROTTLED"


async def test_mfa_attempt_limit_is_atomic_and_recovers_after_expiry(
    test_user: User, mfa_runtime: Redis
) -> None:
    """真实 Redis 并发计数只有十次通过，键到期后自动恢复。"""

    async def attempt() -> bool:
        try:
            await mfa_service._enforce_attempt(test_user, "auth.mfa.challenge")
        except mfa_service.MfaError as error:
            assert error.code == "MFA_THROTTLED"
            return False
        return True

    assert sum(await asyncio.gather(*(attempt() for _ in range(11)))) == 10
    key = f"{mfa_service._REPLAY_KEY.format(user_id=test_user.id)}:attempt:auth.mfa.challenge"
    assert 0 < await mfa_runtime.ttl(key) <= 300
    await mfa_runtime.expire(key, 1)
    await asyncio.sleep(1.1)
    assert await attempt()


async def test_mfa_rate_guard_failure_is_audited_and_closed(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """绑定服务的计数缓存故障也关闭入口，拒绝审计不包含凭据。"""
    unavailable = AsyncMock()
    unavailable.eval.side_effect = ConnectionError("offline")
    monkeypatch.setattr(mfa_service, "redis_client", unavailable)
    with pytest.raises(mfa_service.MfaError) as failure:
        await mfa_service.begin_enrollment(db, test_user)
    assert failure.value.code == "MFA_GUARD_UNAVAILABLE"
    assert failure.value.status_code == 503
    await db.rollback()
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "auth.mfa.setup", AuditEvent.outcome == "failure"
        )
    )
    assert event is not None
    assert event.detail == {"reason": "MFA_GUARD_UNAVAILABLE"}


@pytest.mark.parametrize("failure", ["session_write", "session_audit"])
async def test_enrollment_session_failure_preserves_safe_retry(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    """最终会话准备失败不能提交尚未交付恢复码的绑定。"""
    from sqlalchemy.exc import SQLAlchemyError

    from app.models.tool_runtime import SecretRecord
    from app.services.governance import audit_service

    test_user.role = "operator"
    await db.commit()
    login = await client.post(
        "/api/v1/auth/login", json={"email": test_user.email, "password": "Test1234!"}
    )
    headers = {"Authorization": f"Bearer {login.json()['mfaToken']}"}
    setup = await client.post("/api/v1/auth/mfa/setup", headers=headers)
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    now = time.time()
    monkeypatch.setattr(mfa_service.time, "time", lambda: now)
    original_ref = test_user.mfa_secret_ref
    original_setex = auth_service.redis_client.setex.side_effect
    original_audit = audit_service.record
    did_fail = False

    async def audit(db_session: AsyncSession, **kwargs: object) -> None:
        nonlocal did_fail
        if kwargs.get("action") == "auth.login.mfa" and not did_fail:
            did_fail = True
            raise SQLAlchemyError("audit unavailable")
        await original_audit(db_session, **kwargs)

    if failure == "session_write":
        auth_service.redis_client.setex.side_effect = ConnectionError("session unavailable")
    else:
        monkeypatch.setattr(audit_service, "record", audit)
    failed = await client.post(
        "/api/v1/auth/mfa/verify", headers=headers, json={"code": pyotp.TOTP(secret).at(now)}
    )
    assert failed.status_code == 503, failed.text
    assert "auth" not in failed.json() and "recoveryCodes" not in failed.json()
    await db.refresh(test_user)
    assert test_user.mfa_enabled is False
    assert test_user.mfa_secret_ref == original_ref
    assert test_user.mfa_recovery_ref is None
    refs = (
        await db.scalars(select(SecretRecord).where(SecretRecord.owner_id == test_user.id))
    ).all()
    assert len(refs) == 1
    for call in auth_service.redis_client.setex.call_args_list:
        assert await auth_service.redis_client.get(call.args[0]) is None
    auth_service.redis_client.setex.side_effect = original_setex
    monkeypatch.setattr(audit_service, "record", original_audit)
    retry = await client.post(
        "/api/v1/auth/mfa/verify", headers=headers, json={"code": pyotp.TOTP(secret).at(now + 30)}
    )
    assert retry.status_code == 200, retry.text
    assert len(retry.json()["recoveryCodes"]) == 10
    assert retry.json()["auth"]["access_token"]


@pytest.mark.parametrize(
    "endpoint, action", [("setup", "auth.mfa.setup"), ("verify", "auth.mfa.enabled")]
)
@pytest.mark.parametrize("malformed", [False, True])
async def test_invalid_enrollment_credentials_have_durable_anonymous_audit(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    endpoint: str,
    action: str,
    malformed: bool,
) -> None:
    """过期或畸形绑定令牌的拒绝审计保留用途，且不采信未验证身份。"""
    token = (
        "invalid.jwt.token"
        if malformed
        else jwt.encode(
            {"sub": str(test_user.id), "type": "mfa_enrollment", "exp": 1},
            settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
        )
    )
    response = await client.post(
        f"/api/v1/auth/mfa/{endpoint}",
        headers={"Authorization": f"Bearer {token}"},
        json={"code": "123456"},
    )
    assert response.status_code == 401
    await db.rollback()
    event = await db.scalar(
        select(AuditEvent).where(AuditEvent.action == action, AuditEvent.outcome == "failure")
    )
    assert event is not None
    assert event.actor_user_id is None
    assert event.actor_role is None
    assert event.tenant_id is None
    assert event.detail == {"reason": "MFA_TOKEN_INVALID"}
    assert token not in str(event.detail)
