"""测试配置 — 全局 fixtures。

使用 NullPool 禁用连接池，确保每次 DB 操作都获得独立连接，
彻底避免 pytest-asyncio 不同事件循环间共享 asyncpg 连接的冲突。
"""

import asyncio
import os
import uuid
from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

# 每个 pytest 进程用自己的库：xdist 下取 worker id，单进程下取 pid。
# 共用一个库时 pytest_sessionstart 的建表会把并发进程的表删掉。
# 基础 URL 从环境变量读取，便于 CI 或本机改端口/账号而不用改代码。
_BASE_DATABASE_URL = make_url(
    os.environ.get(
        "TEST_DATABASE_URL", "postgresql+asyncpg://yuanai:password@localhost:5433/yuanai_test"
    )
)
_WORKER_ID = os.environ.get("PYTEST_XDIST_WORKER") or f"pid{os.getpid()}"
_TEST_DATABASE_NAME = f"{_BASE_DATABASE_URL.database}_{_WORKER_ID}"
# 建库/删库不能在目标库自身的连接里做，统一走 postgres 维护库
_ADMIN_DATABASE_URL = _BASE_DATABASE_URL.set(database="postgres").render_as_string(
    hide_password=False
)

os.environ["DATABASE_URL"] = _BASE_DATABASE_URL.set(database=_TEST_DATABASE_NAME).render_as_string(
    hide_password=False
)
os.environ["JWT_SECRET_KEY"] = "test-secret-key-for-unit-tests"
# 生产模式校验要求独立于 JWT 的节点参数加密密钥；测试给固定派生源即可
os.environ["EXECUTION_NODE_ENCRYPTION_KEY"] = "test-execution-node-encryption-key"
os.environ["REDIS_URL"] = "redis://localhost:6379/1"
os.environ["QR_LOGIN_API_BASE_URL"] = "http://127.0.0.1:8000/api/v1"
# 模型目录集成测试使用虚拟凭据，避免 CI 因没有真实 provider key 而返回空目录。
# 真实 provider 调用仍由各测试显式 mock，不会向外部 API 发起请求。
os.environ["DEEPSEEK_API_KEY"] = "test-deepseek-key"
os.environ["AGNES_API_KEY"] = "test-agnes-key"
# 邮箱验证码：测试环境统一启用调试后门 "888888"，跳过真实 SMTP 发送与 Redis 校验
os.environ["VERIFY_CODE_DEBUG_BYPASS"] = "888888"
# 存储后端：测试环境走本地文件系统，无需 MinIO
os.environ["STORAGE_BACKEND"] = "local"
os.environ.setdefault("LOCAL_UPLOADS_DIR", "./uploads-test")

from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.core.security import create_access_token, hash_password, mfa_binding  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402

TEST_DATABASE_URL = os.environ["DATABASE_URL"]

# NullPool：不使用连接池，每次获取新连接，避免跨 event loop 共享连接
test_engine = create_async_engine(TEST_DATABASE_URL, echo=False, poolclass=NullPool)
TestSessionLocal = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)

_TRUNCATE_SQL = text(
    # 清单必须显式列全：任何不以 users 为外键根的新表都会在用例之间静默串状态（S27）。
    "TRUNCATE TABLE qr_login_events, qr_login_challenges, message_files, messages, "
    "file_upload_sessions, files, media_generation_tasks, push_subscriptions, "
    "expo_push_tokens, "
    "conversation_shares, conversations, tool_executions, artifacts, resource_grants, "
    "execution_nodes, mcp_servers, tool_connections, secret_records, "
    "persona_candidates, assistant_persona_versions, assistant_personas, "
    "memory_relations, memories, knowledge_chunks, knowledge_documents, "
    "knowledge_sources, knowledge_base_members, knowledge_bases, ingestion_jobs, "
    "skill_evaluations, skill_installations, skill_versions, skills, "
    "automation_runs, automation_triggers, automations, webhook_endpoints, "
    "agent_model_calls, agent_events, agent_steps, approval_requests, agent_runs, assistants, "
    "feature_flags, safety_events, audit_events, model_configs, model_prices, "
    "user_budgets, policy_versions, data_jobs, data_retentions, "
    "break_glass_requests, tenants, users "
    "RESTART IDENTITY CASCADE"
)


def _is_xdist_controller(config: pytest.Config) -> bool:
    """判断当前进程是否 xdist 主进程：主进程不跑测试，也就不需要数据库。"""
    return getattr(config.option, "dist", "no") != "no" and not hasattr(config, "workerinput")


async def _run_on_admin_db(*statements: str) -> None:
    """在 postgres 维护库上以 AUTOCOMMIT 执行建库/删库语句。"""
    engine = create_async_engine(
        _ADMIN_DATABASE_URL, poolclass=NullPool, isolation_level="AUTOCOMMIT"
    )
    try:
        async with engine.connect() as conn:
            for statement in statements:
                await conn.execute(text(statement))
    finally:
        await engine.dispose()


def pytest_sessionstart(session: pytest.Session) -> None:
    """同步钩子：建本进程专属数据库并建表（独立 asyncio.run，不影响测试 event loop）。"""
    if _is_xdist_controller(session.config):
        return

    async def _create() -> None:
        # 先 DROP：上一轮被 Ctrl-C 打断、或 pid 复用时会留下同名库
        await _run_on_admin_db(
            f'DROP DATABASE IF EXISTS "{_TEST_DATABASE_NAME}" WITH (FORCE)',
            f'CREATE DATABASE "{_TEST_DATABASE_NAME}"',
        )
        engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
        async with engine.begin() as conn:
            # 建表前必须装好扩展：embedding 列的类型依赖 vector，
            # 检索关键词臂的 word_similarity 依赖 pg_trgm，
            # 而测试库走 create_all 而非 Alembic，拿不到迁移里的 CREATE EXTENSION。
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await conn.run_sync(Base.metadata.create_all)
            # 审计表不可变触发器同样只存在于迁移里，这里手动补齐（与 z3f4a5b6c7d8 一致）
            await conn.execute(
                text(
                    "CREATE OR REPLACE FUNCTION audit_events_immutable() RETURNS trigger AS $$ "
                    "BEGIN RAISE EXCEPTION 'audit_events is append-only'; END; "
                    "$$ LANGUAGE plpgsql"
                )
            )
            await conn.execute(
                text("DROP TRIGGER IF EXISTS audit_events_immutable ON audit_events")
            )
            await conn.execute(
                text(
                    "CREATE TRIGGER audit_events_immutable BEFORE UPDATE OR DELETE ON audit_events "
                    "FOR EACH ROW EXECUTE FUNCTION audit_events_immutable()"
                )
            )
        await engine.dispose()

    asyncio.run(_create())


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """同步钩子：所有测试结束后删掉本进程专属数据库。"""
    if _is_xdist_controller(session.config):
        return
    # 测试中跑过的后台 worker 可能在连接池里留下绑在已关闭事件循环上的连接，
    # 它们在服务端仍然存活，只有 FORCE 能把库删掉。
    asyncio.run(_run_on_admin_db(f'DROP DATABASE IF EXISTS "{_TEST_DATABASE_NAME}" WITH (FORCE)'))


@pytest.fixture(autouse=True)
def mock_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock Redis 避免跨 event loop 共享连接问题。存储为字典模拟 KV 行为。

    同一份 mock 同时挂到 auth_service 与 verify_code_service，保证两个模块看到一致视图。
    """
    from unittest.mock import AsyncMock

    import app.services.auth_service as auth_svc
    import app.services.qr_login_service as qr_login_svc
    import app.services.verify_code_service as vc_svc

    store: dict[str, str] = {}
    counters: dict[str, int] = {}

    async def fake_setex(key: str, ttl: int, value: str) -> bool:
        store[key] = value
        return True

    async def fake_get(key: str) -> str | None:
        return store.get(key)

    async def fake_delete(*keys: str) -> int:
        deleted = 0
        for key in keys:
            if key in store:
                del store[key]
                deleted += 1
        return deleted

    async def fake_scan_iter(match: str) -> AsyncGenerator[str, None]:
        prefix = match.removesuffix("*")
        for key in list(store):
            if key.startswith(prefix):
                yield key

    async def fake_incr(key: str) -> int:
        next_value = counters.get(key, 0) + 1
        counters[key] = next_value
        return next_value

    async def fake_expire(key: str, ttl: int) -> bool:
        del key, ttl
        return True

    mock = AsyncMock()
    mock.setex.side_effect = fake_setex
    mock.get.side_effect = fake_get
    mock.delete.side_effect = fake_delete
    mock.scan_iter = fake_scan_iter
    mock.incr.side_effect = fake_incr
    mock.expire.side_effect = fake_expire

    monkeypatch.setattr(auth_svc, "redis_client", mock)
    monkeypatch.setattr(qr_login_svc, "redis_client", mock)
    monkeypatch.setattr(vc_svc, "redis_client", mock)


@pytest.fixture(autouse=True)
def enable_agent_for_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试 API 合约时显式开启内部功能，生产默认值仍保持关闭。"""
    monkeypatch.setattr(settings, "agent_enabled", True)


@pytest.fixture(autouse=True)
async def truncate_tables() -> AsyncGenerator[None, None]:
    """每个测试结束后 TRUNCATE 所有表，保证数据隔离。"""
    yield
    async with TestSessionLocal() as session:
        await session.execute(_TRUNCATE_SQL)
        await session.commit()


@pytest.fixture
async def db() -> AsyncGenerator[AsyncSession, None]:
    """提供测试专用 DB session（NullPool，每次独立连接）。"""
    async with TestSessionLocal() as session:
        yield session


@pytest.fixture
async def client(db: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """注入测试 DB 的 HTTP 客户端，覆盖 get_db 依赖。"""

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
async def test_user(db: AsyncSession) -> User:
    """创建并持久化绑定 personal 租户的测试用户（密码: Test1234!）。

    核心表 tenant_id 列 NOT NULL 之后，任何写库测试都要求用户先有租户，
    因此首次写入用户前必须绑定租户再提交。
    """
    from app.services.governance.tenant_service import ensure_personal_tenant

    user = User(
        id=uuid.uuid4(),
        email="test@example.com",
        username="testuser",
        hashed_password=hash_password("Test1234!"),
    )
    db.add(user)
    await ensure_personal_tenant(db, user)
    await db.commit()
    await db.refresh(user)
    return user


@pytest.fixture
def auth_headers(test_user: User) -> dict[str, str]:
    """返回携带有效 access token 的 Authorization 头。"""
    token = create_access_token(str(test_user.id))
    return {"Authorization": f"Bearer {token}"}


async def _user_with_role(db: AsyncSession, *, role: str, email: str, username: str) -> User:
    """按角色创建绑定 personal 租户的测试用户（密码: Test1234!）。"""
    from app.services.governance.tenant_service import ensure_personal_tenant

    user = User(
        id=uuid.uuid4(),
        email=email,
        username=username,
        hashed_password=hash_password("Test1234!"),
        role=role,
        # 权限测试显式持有合成绑定证明；真实 MFA 测试另外建立密文绑定。
        mfa_enabled=role in {"operator", "security_admin", "platform_admin"},
        mfa_secret_ref="fixture-mfa-binding"
        if role in {"operator", "security_admin", "platform_admin"}
        else None,
    )
    db.add(user)
    await ensure_personal_tenant(db, user)
    await db.commit()
    await db.refresh(user)
    return user


def _headers_for(user: User) -> dict[str, str]:
    """为指定用户签发 access token 并组装 Authorization 头。"""
    proof = mfa_binding(user.mfa_secret_ref) if user.mfa_enabled and user.mfa_secret_ref else None
    token = create_access_token(str(user.id), mfa=proof)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def admin_user(db: AsyncSession) -> User:
    """platform_admin 角色测试用户（权限矩阵全量）。"""
    return await _user_with_role(
        db, role="platform_admin", email="admin@example.com", username="adminuser"
    )


@pytest.fixture
def admin_auth_headers(admin_user: User) -> dict[str, str]:
    """platform_admin 用户的 Authorization 头。"""
    return _headers_for(admin_user)


@pytest.fixture
async def operator_user(db: AsyncSession) -> User:
    """operator 角色测试用户（运营只读 + 工具/节点/模型写）。"""
    return await _user_with_role(
        db, role="operator", email="operator@example.com", username="operatoruser"
    )


@pytest.fixture
def operator_auth_headers(operator_user: User) -> dict[str, str]:
    """operator 用户的 Authorization 头。"""
    return _headers_for(operator_user)


@pytest.fixture
async def support_user(db: AsyncSession) -> User:
    """support 角色测试用户（仅脱敏诊断）。"""
    return await _user_with_role(
        db, role="support", email="support@example.com", username="supportuser"
    )


@pytest.fixture
def support_auth_headers(support_user: User) -> dict[str, str]:
    """support 用户的 Authorization 头。"""
    return _headers_for(support_user)


@pytest.fixture
async def security_admin_user(db: AsyncSession) -> User:
    """security_admin 角色测试用户（审计/策略/break-glass 安全簇）。"""
    return await _user_with_role(
        db, role="security_admin", email="security@example.com", username="securityuser"
    )


@pytest.fixture
def security_admin_auth_headers(security_admin_user: User) -> dict[str, str]:
    """security_admin 用户的 Authorization 头。"""
    return _headers_for(security_admin_user)
