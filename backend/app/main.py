import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.rate_limits import enforce_request_limits
from app.api.v1 import (
    admin,
    admin_agent,
    admin_runs,
    agent,
    auth,
    automations,
    break_glass,
    chat,
    knowledge,
    me,
    media,
    memories,
    models,
    notifications,
    personas,
    qr_login,
    share,
    skills,
    tools,
    voice,
    webhooks,
)
from app.api.v1 import files as files_router
from app.api.v1.admin import approvals as admin_approvals
from app.core.config import settings
from app.core.database import engine
from app.core.metrics import render_metrics
from app.core.redis import redis_client
from app.observability import tracing


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """应用生命周期管理。

    Startup：
      - 若使用 S3 后端，确保目标 bucket 存在（MinIO 首次启动时需自动创建）。
      - 初始化 OTel 追踪（未配置 OTLP 端点时 no-op）与 Sentry（未配置 DSN 时不初始化）。
    Shutdown：显式关闭所有 AI 单例 client，规避 httpx GC 时的
    ``AsyncHttpxClientWrapper.__del__`` 报错。
    """
    # ── startup ──────────────────────────────────────────────
    from app.services.ai_service import _AI_CLIENTS
    from app.services.media_generation_service import run_media_generation_worker
    from app.services.storage_service import storage
    from app.workers.data_rights_worker import run_data_rights_worker

    # 连接池里的 asyncpg 连接绑定在创建它的事件循环上。进程内重启 lifespan 时
    # （测试里的多个 TestClient、热重载）池中可能残留属于已关闭循环的连接，
    # 后台 worker 拿到就会报 "attached to a different loop"。启动时先清空。
    await engine.dispose()
    # 同理，_AI_CLIENTS 里的 httpx client 持有绑定在创建循环上的 keep-alive socket。
    # 这些 client 可能是在任何 lifespan 之外建的（例如直接用 ASGITransport 的测试），
    # 本次 lifespan 并不拥有它们，关闭阶段 await close() 会报 "Event loop is closed"。
    # 已关闭的循环上无法再关它的 socket，只能丢弃引用，交给 GC。
    _AI_CLIENTS.clear()
    # 可观测性初始化：无 OTLP 端点 / Sentry DSN 时均为 no-op，主链路零影响。
    provider = tracing.setup()
    if provider is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(_app, tracer_provider=provider)
    if settings.sentry_dsn:
        import sentry_sdk

        sentry_sdk.init(dsn=settings.sentry_dsn)
    if hasattr(storage, "ensure_bucket"):
        try:
            await storage.ensure_bucket()
        except Exception:
            # 应用启动时 MinIO 可能尚未就绪，稍后请求时再报错即可
            pass
    stop_media_worker = asyncio.Event()
    media_worker = asyncio.create_task(run_media_generation_worker(stop_media_worker))
    stop_data_worker = asyncio.Event()
    data_worker = asyncio.create_task(run_data_rights_worker(stop_data_worker))
    try:
        yield
    finally:
        stop_data_worker.set()
        data_worker.cancel()
        with suppress(asyncio.CancelledError):
            await data_worker
        stop_media_worker.set()
        await media_worker
        for client in _AI_CLIENTS.values():
            await client.close()
        _AI_CLIENTS.clear()
        await engine.dispose()


app = FastAPI(
    title="yuanai API",
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
    dependencies=[Depends(enforce_request_limits)],
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3004",
        "http://127.0.0.1:3004",
        "http://localhost:5173",
        "yuanai-app://renderer",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# storage_backend=local 时才挂载本地上传目录；S3 走桶自身的 public URL，无需静态挂载
if settings.storage_backend.lower() == "local":
    os.makedirs(settings.local_uploads_dir, exist_ok=True)
    app.mount("/uploads", StaticFiles(directory=settings.local_uploads_dir), name="uploads")

app.include_router(auth.router, prefix="/api/v1")
app.include_router(qr_login.router, prefix="/api/v1")
app.include_router(chat.router, prefix="/api/v1")
app.include_router(media.router, prefix="/api/v1")
app.include_router(media.chat_media_router, prefix="/api/v1")
app.include_router(models.router, prefix="/api/v1")
app.include_router(notifications.router, prefix="/api/v1")
app.include_router(share.router, prefix="/api/v1")
app.include_router(files_router.router, prefix="/api/v1")
app.include_router(voice.router, prefix="/api/v1")
app.include_router(agent.router, prefix="/api/v1")
app.include_router(personas.router, prefix="/api/v1")
app.include_router(personas.candidates_router, prefix="/api/v1")
app.include_router(admin_agent.router, prefix="/api/v1")
for _admin_router in admin.ALL_ROUTERS:
    app.include_router(_admin_router, prefix="/api/v1")
app.include_router(admin_approvals.approvals, prefix="/api/v1")
app.include_router(admin_approvals.automations, prefix="/api/v1")
app.include_router(break_glass.router, prefix="/api/v1")
app.include_router(admin_runs.router, prefix="/api/v1")
app.include_router(me.router, prefix="/api/v1")
app.include_router(tools.router, prefix="/api/v1")
app.include_router(memories.router, prefix="/api/v1")
app.include_router(skills.router, prefix="/api/v1")
app.include_router(knowledge.router, prefix="/api/v1")
app.include_router(automations.router, prefix="/api/v1")
app.include_router(webhooks.automation_router, prefix="/api/v1")
app.include_router(webhooks.router, prefix="/api/v1")


@app.get("/health")
async def health_check() -> dict[str, object]:
    """健康检查：逐组件探活 DB 与 Redis，各 1 秒超时。

    失败组件如实标 ``fail`` 且整体状态为 ``degraded``，HTTP 仍返回 200 ——
    探针只判断进程可达，组件级故障交给告警按 ``components`` 字段处理。
    """

    components = {"db": await _check_database(), "redis": await _check_redis()}
    status = "ok" if all(value == "ok" for value in components.values()) else "degraded"
    return {"status": status, "components": components}


async def _check_database() -> str:
    """执行一次 ``SELECT 1``，1 秒内未完成或出错按组件不可用处理。"""

    try:
        async with asyncio.timeout(1.0):
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
    except Exception:
        # 任何失败（连接、认证、超时）都等价：组件当前不可用。
        return "fail"
    return "ok"


async def _check_redis() -> str:
    """执行一次 Redis ``PING``，1 秒内未完成或出错按组件不可用处理。"""

    try:
        async with asyncio.timeout(1.0):
            await redis_client.ping()
    except Exception:
        return "fail"
    return "ok"


@app.get("/metrics", response_class=PlainTextResponse)
async def metrics() -> str:
    """Prometheus 抓取端点。

    只暴露聚合计数与分布，标签全是低基数枚举（状态、模型、工具、方向、原因），
    不含用户内容、原始用户标识或凭证，因此与 ``/health`` 一样不要求认证；
    生产环境应在入口层把本路径限制为内网采集器可达。
    """

    return render_metrics()
