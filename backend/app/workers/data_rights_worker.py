"""随 API 启停的数据权利 worker；数据库任务状态支持重启恢复。"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import String, cast, func, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.database import engine
from app.models.data_rights import DataJob
from app.models.memory import Memory
from app.models.tool_runtime import ToolExecution, ToolExecutionStatus
from app.models.user import User
from app.services.governance import audit_service
from app.services.governance.data_deletion import DataRightsError, delete_item, target_ids
from app.services.governance.data_export import EXPORT_CATEGORIES, export_category
from app.services.governance.data_rights import deletion_categories
from app.services.governance.retention_service import sweep_retentions
from app.services.memory_node import LocalMemoryApprovalTimeoutError, LocalMemoryUnavailableError
from app.services.secret_store import SecretStoreUnavailableError
from app.services.tool_runtime_service import ToolRuntimeService

logger = logging.getLogger(__name__)
_WORKER_LOCK = 730824
_POLL_SECONDS = 1


async def advance_job(db: AsyncSession, job: DataJob) -> None:
    """每轮持久化一个类别或一项真实删除，异常与重启不丢失已完成进度。"""
    job.status = "running"
    await db.commit()
    if job.operation == "export":
        category = EXPORT_CATEGORIES[job.stage]
        section = await export_category(db, job, category)
        job.payload = {**(job.payload or {}), category: section}
        job.stage += 1
        job.completed_items = job.stage
        finished = job.stage == len(EXPORT_CATEGORIES)
    else:
        categories = deletion_categories(job)
        finished = False
        while job.stage < len(categories):
            category = categories[job.stage]
            identifier = await db.scalar(target_ids(job, category).order_by("id").limit(1))
            if identifier is None:
                job.stage += 1
                continue
            if category == "account":
                # 受理后已禁用新认证；最终再确认没有迟到的业务对象。
                for previous in categories[:-1]:
                    if await db.scalar(target_ids(job, previous).limit(1)):
                        job.stage = 0
                        await db.commit()
                        return
            await delete_item(db, job, category, identifier)
            job.completed_items += 1
            break
        finished = job.stage >= len(categories)
    job.total_items = max(job.total_items, job.completed_items)
    job.progress = min(99, int(job.completed_items * 100 / max(1, job.total_items)))
    if finished:
        job.status, job.progress, job.finished_at = "completed", 100, datetime.now(UTC)
        if job.operation == "export":
            job.payload = {
                "format_version": 1,
                "exported_at": job.finished_at.isoformat(),
                "snapshot_before": job.created_at.isoformat(),
                "local_bodies_included": False,
                **(job.payload or {}),
            }
            job.expires_at = job.finished_at + timedelta(days=1)
        else:
            job.payload = None
        await audit_service.record(
            db,
            action=f"data.{job.operation}_completed",
            actor_user_id=job.user_id,
            tenant_id=job.tenant_id,
            resource_type="data_job",
            resource_id=str(job.id),
            detail={"scope": job.scope, "completed_items": job.completed_items},
        )
    await db.commit()


def _error_code(error: BaseException) -> str:
    if isinstance(error, DataRightsError):
        return error.code
    if isinstance(error, LocalMemoryApprovalTimeoutError):
        return "LOCAL_MEMORY_APPROVAL_TIMEOUT"
    if isinstance(error, LocalMemoryUnavailableError):
        return "LOCAL_MEMORY_NODE_UNAVAILABLE"
    if isinstance(error, SecretStoreUnavailableError):
        return "DATA_SECRET_DELETE_UNAVAILABLE"
    if isinstance(error, (BotoCoreError, ClientError, OSError)):
        return "DATA_STORAGE_UNAVAILABLE"
    return "DATA_JOB_FAILED"


async def fail_job(db: AsyncSession, identifier: uuid.UUID, code: str) -> None:
    """记录稳定错误并按锁定时的版本恢复账号，不覆盖之后发生的管理员修改。"""
    job = await db.get(DataJob, identifier)
    if job is None:
        return
    if job.operation != "export" and job.scope in {"memories", "all_account"}:
        pending = list(
            await db.scalars(
                select(ToolExecution).where(
                    ToolExecution.user_id == job.user_id,
                    ToolExecution.tenant_id == job.tenant_id,
                    ToolExecution.tool_name == "memory.delete",
                    ToolExecution.created_at >= job.created_at,
                    ToolExecution.status.in_(
                        [ToolExecutionStatus.queued, ToolExecutionStatus.running]
                    ),
                )
            )
        )
        runtime = ToolRuntimeService()
        for execution in pending:
            raw_id = execution.arguments_preview.get("memoryId")
            try:
                memory_id = uuid.UUID(str(raw_id))
            except ValueError:
                continue
            memory = await db.scalar(
                select(Memory).where(
                    Memory.id == memory_id,
                    Memory.id.in_(target_ids(job, "memories")),
                    Memory.node_id == execution.node_id,
                )
            )
            if memory is not None:
                # 未确认的幂等删除可重试；把本任务残留显式终结，不能阻塞下次注销。
                await runtime.fail_execution(
                    execution,
                    code="DATA_DELETE_INTERRUPTED",
                    message="本机清除未确认，请重新发起",
                    db=db,
                )
    locked_at = (job.payload or {}).get("locked_user_updated_at")
    if job.scope == "all_account" and job.operation == "delete" and isinstance(locked_at, str):
        await db.execute(
            update(User)
            .where(
                User.id == job.user_id,
                User.tenant_id == job.tenant_id,
                User.is_active.is_(False),
                User.updated_at == datetime.fromisoformat(locked_at),
            )
            .values(is_active=True)
        )
    job.status, job.error, job.finished_at = "failed", code, datetime.now(UTC)
    await audit_service.record(
        db,
        action=f"data.{job.operation}_failed",
        actor_user_id=job.user_id,
        tenant_id=job.tenant_id,
        resource_type="data_job",
        resource_id=str(job.id),
        outcome="failure",
        detail={"code": code, "completed_items": job.completed_items},
    )
    await db.commit()


async def run_data_rights_once(database: AsyncEngine = engine) -> bool:
    """用连接级锁避免多 API 进程重复执行；连接断开即释放，running 任务可重新认领。"""
    async with database.connect() as connection:
        acquired = await connection.scalar(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": _WORKER_LOCK}
        )
        await connection.commit()
        if not acquired:
            return False
        try:
            factory = async_sessionmaker(connection, expire_on_commit=False)
            async with factory() as db:
                job = await db.scalar(
                    select(DataJob)
                    .where(DataJob.status.in_(["pending", "running"]))
                    .order_by(DataJob.updated_at, DataJob.created_at)
                    .limit(1)
                )
                if job is not None:
                    identifier = job.id
                    try:
                        await advance_job(db, job)
                    except (
                        RuntimeError,
                        ValueError,
                        TypeError,
                        KeyError,
                        SQLAlchemyError,
                        BotoCoreError,
                        ClientError,
                        OSError,
                        LocalMemoryUnavailableError,
                    ) as error:
                        await db.rollback()
                        await fail_job(db, identifier, _error_code(error))
                    return True
                await db.execute(
                    update(DataJob)
                    .where(
                        DataJob.operation == "export",
                        DataJob.expires_at <= func.now(),
                        DataJob.payload.is_not(None),
                        cast(DataJob.payload, String) != "null",
                    )
                    .values(payload=None)
                )
                await db.commit()
                await sweep_retentions(db)
            return False
        finally:
            if connection.in_transaction():
                await connection.rollback()
            await connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _WORKER_LOCK})
            await connection.commit()


async def run_data_rights_worker(stop: asyncio.Event) -> None:
    """持续消费数据任务与保留策略；外部服务失败后退避，关闭时可中断节点等待。"""
    while not stop.is_set():
        try:
            if await run_data_rights_once():
                await asyncio.sleep(0)
                continue
        except (
            SQLAlchemyError,
            RuntimeError,
            ValueError,
            OSError,
            BotoCoreError,
            ClientError,
        ) as error:
            logger.warning("数据权利 worker 本轮失败：%s", _error_code(error))
        try:
            await asyncio.wait_for(stop.wait(), timeout=_POLL_SECONDS)
        except TimeoutError:
            continue
