"""数据权利请求、所有权校验、进度与本机存储清单。"""

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.automation import Automation, AutomationStatus
from app.models.data_rights import DataJob, DataRetention
from app.models.memory import Memory, MemoryStorageLocation
from app.models.tool_runtime import ExecutionNode, ExecutionNodeStatus
from app.models.user import User
from app.schemas.data_rights import (
    DataJobPage,
    DataJobResponse,
    DataOperation,
    DataRetentionResponse,
    DataRetentionUpdate,
    DataScope,
    LocalNodePage,
    LocalNodeResponse,
)
from app.services.governance import audit_service
from app.services.governance.data_deletion import (
    DELETE_CATEGORIES,
    DataRightsError,
    ensure_account_idle,
    target_ids,
)
from app.services.governance.data_export import EXPORT_CATEGORIES
from app.services.tool_runtime_service import select_fresh_node


def job_response(job: DataJob) -> DataJobResponse:
    """生成不含导出正文或回执密钥的任务摘要。"""
    result = DataJobResponse.model_validate(job)
    result.download_available = (
        job.operation == "export"
        and job.status == "completed"
        and job.payload is not None
        and job.expires_at is not None
        and job.expires_at > datetime.now(UTC)
    )
    return result


async def lock_storage_write(db: AsyncSession, user: User) -> None:
    """持有用户键共享锁直到上传提交，与注销受理互斥并拒绝迟到的失效身份。"""
    current = await db.scalar(
        select(User)
        .where(User.id == user.id, User.tenant_id == user.tenant_id)
        .with_for_update(read=True, key_share=True)
        .execution_options(populate_existing=True)
    )
    if current is None or not current.is_active:
        raise DataRightsError("AUTH_ACCOUNT_DISABLED", 403)


async def request_job(
    db: AsyncSession,
    user: User,
    operation: DataOperation,
    scope: DataScope = "all_account",
    node_id: uuid.UUID | None = None,
) -> DataJobResponse:
    """串行受理同一用户的数据任务，持久化后由生命周期 worker 消费。"""
    await db.scalar(
        select(User).where(User.id == user.id, User.tenant_id == user.tenant_id).with_for_update()
    )
    busy = await db.scalar(
        select(DataJob.id)
        .where(
            DataJob.user_id == user.id,
            DataJob.tenant_id == user.tenant_id,
            DataJob.status.in_(["pending", "running"]),
        )
        .limit(1)
    )
    if busy is not None:
        raise DataRightsError("DATA_JOB_IN_PROGRESS")
    if operation == "delete" and scope == "all_account":
        await ensure_account_idle(db, user)
    if operation == "purge_local":
        node = await get_owned_node(db, user, node_id)
        if (
            await select_fresh_node(
                user_id=user.id, node_id=node.id, tool_name="memory.delete", db=db
            )
            is None
        ):
            raise DataRightsError("NODE_OFFLINE")
    receipt = (
        secrets.token_urlsafe(32) if operation == "delete" and scope == "all_account" else None
    )
    now = datetime.now(UTC)
    job = DataJob(
        id=uuid.uuid4(),
        user_id=user.id,
        tenant_id=user.tenant_id,
        operation=operation,
        scope="memories" if operation == "purge_local" else scope,
        node_id=node_id,
        created_at=now,
        updated_at=now,
        receipt_hash=hashlib.sha256(receipt.encode()).hexdigest() if receipt else None,
        expires_at=now + timedelta(days=7 if receipt else 1),
    )
    db.add(job)
    await db.flush()
    if operation != "export":
        await db.execute(
            update(DataJob)
            .where(
                DataJob.user_id == user.id,
                DataJob.tenant_id == user.tenant_id,
                DataJob.operation == "export",
            )
            .values(payload=None, expires_at=now)
        )
    if operation == "delete" and scope == "all_account":
        # 先使已有令牌失效，周期自动化也停止生成新任务；失败时按版本恢复登录。
        user.is_active = False
        user.updated_at = now
        job.payload = {"locked_user_updated_at": now.isoformat()}
        await db.execute(
            update(Automation)
            .where(
                Automation.user_id == user.id,
                Automation.tenant_id == user.tenant_id,
                Automation.status == AutomationStatus.active,
            )
            .values(status=AutomationStatus.paused)
        )
    categories = EXPORT_CATEGORIES if operation == "export" else deletion_categories(job)
    job.total_items = (
        len(categories)
        if operation == "export"
        else sum(
            [
                int(
                    await db.scalar(
                        select(func.count()).select_from(target_ids(job, category).subquery())
                    )
                    or 0
                )
                for category in categories
            ]
        )
    )
    await audit_service.record(
        db,
        action=f"data.{operation}_requested",
        actor=user,
        resource_type="data_job",
        resource_id=str(job.id),
        detail={"scope": job.scope},
    )
    await db.commit()
    result = job_response(job)
    result.receipt_token = receipt
    return result


def deletion_categories(job: DataJob) -> tuple[str, ...]:
    """注销覆盖全部业务域，单类删除只处理对应数据。"""
    return DELETE_CATEGORIES if job.scope == "all_account" else (job.scope,)


async def get_job(db: AsyncSession, user: User, identifier: uuid.UUID) -> DataJob:
    """任务查询和下载共用所有者与租户边界。"""
    job = await db.scalar(
        select(DataJob).where(
            DataJob.id == identifier,
            DataJob.user_id == user.id,
            DataJob.tenant_id == user.tenant_id,
        )
    )
    if job is None:
        raise DataRightsError("DATA_JOB_NOT_FOUND", 404)
    return job


async def list_jobs(db: AsyncSession, user: User, limit: int, offset: int) -> DataJobPage:
    """分页列出本人任务，刷新页面后仍能继续查看进度。"""
    query = select(DataJob).where(DataJob.user_id == user.id, DataJob.tenant_id == user.tenant_id)
    total = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = await db.scalars(
        query.order_by(DataJob.created_at.desc(), DataJob.id.desc()).limit(limit).offset(offset)
    )
    return DataJobPage(jobs=[job_response(job) for job in rows], total=total)


async def download_export(db: AsyncSession, user: User, identifier: uuid.UUID) -> dict[str, object]:
    """只有所有者能下载尚未过期的完整导出包，并留下最小审计。"""
    job = await get_job(db, user, identifier)
    if not job_response(job).download_available:
        raise DataRightsError("DATA_EXPORT_UNAVAILABLE")
    await audit_service.record(
        db,
        action="data.export_downloaded",
        actor=user,
        resource_type="data_job",
        resource_id=str(job.id),
    )
    await db.commit()
    return job.payload or {}


async def read_receipt(db: AsyncSession, identifier: uuid.UUID, token: str) -> DataJobResponse:
    """账号失效后仅凭高熵回执读取该删除任务摘要，不能下载数据或操作账号。"""
    job = await db.get(DataJob, identifier)
    if (
        job is None
        or job.scope != "all_account"
        or job.operation != "delete"
        or job.receipt_hash is None
        or job.expires_at is None
        or job.expires_at <= datetime.now(UTC)
        or not hmac.compare_digest(job.receipt_hash, hashlib.sha256(token.encode()).hexdigest())
    ):
        raise DataRightsError("DATA_JOB_NOT_FOUND", 404)
    return job_response(job)


async def retry_job(db: AsyncSession, user: User, identifier: uuid.UUID) -> DataJobResponse:
    """失败后继续尚未完成的数据删除；已删项不重建，既有进度保留。"""
    await db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    job = await get_job(db, user, identifier)
    if job.status != "failed":
        raise DataRightsError("DATA_JOB_NOT_RETRYABLE")
    if await db.scalar(
        select(DataJob.id)
        .where(
            DataJob.user_id == user.id,
            DataJob.tenant_id == user.tenant_id,
            DataJob.status.in_(["pending", "running"]),
        )
        .limit(1)
    ):
        raise DataRightsError("DATA_JOB_IN_PROGRESS")
    receipt: str | None = None
    if job.operation == "delete" and job.scope == "all_account":
        await ensure_account_idle(db, user)
        locked_at = datetime.now(UTC)
        user.is_active, user.updated_at = False, locked_at
        job.payload = {"locked_user_updated_at": locked_at.isoformat()}
        receipt = secrets.token_urlsafe(32)
        job.receipt_hash = hashlib.sha256(receipt.encode()).hexdigest()
        await db.execute(
            update(Automation)
            .where(
                Automation.user_id == user.id,
                Automation.tenant_id == user.tenant_id,
                Automation.status == AutomationStatus.active,
            )
            .values(status=AutomationStatus.paused)
        )
    job.status, job.error, job.finished_at = "pending", None, None
    job.expires_at = datetime.now(UTC) + timedelta(days=7 if job.receipt_hash else 1)
    await audit_service.record(
        db, action="data.retry", actor=user, resource_type="data_job", resource_id=str(job.id)
    )
    await db.commit()
    response = job_response(job)
    response.receipt_token = receipt
    return response


async def get_retention(db: AsyncSession, user: User) -> DataRetentionResponse:
    """读取本人策略，未设置时不额外限制数据保留。"""
    row = await db.scalar(
        select(DataRetention).where(
            DataRetention.user_id == user.id, DataRetention.tenant_id == user.tenant_id
        )
    )
    return DataRetentionResponse.model_validate(row) if row else DataRetentionResponse()


async def save_retention(
    db: AsyncSession, user: User, request: DataRetentionUpdate
) -> DataRetentionResponse:
    """保存明确给出的期限，周期消费者会真实清除已过期数据。"""
    await db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    row = await db.get(DataRetention, user.id)
    if row is None:
        row = DataRetention(user_id=user.id, tenant_id=user.tenant_id)
        db.add(row)
    if row.tenant_id != user.tenant_id:
        raise DataRightsError("DATA_RETENTION_NOT_FOUND", 404)
    for field in request.model_fields_set:
        setattr(row, field, getattr(request, field))
    row.last_swept_at, row.last_error = None, None
    await audit_service.record(
        db,
        action="data.retention_updated",
        actor=user,
        resource_type="user",
        resource_id=str(user.id),
        detail=request.model_dump(exclude_unset=True),
    )
    await db.commit()
    return DataRetentionResponse.model_validate(row)


async def get_owned_node(
    db: AsyncSession, user: User, identifier: uuid.UUID | None
) -> ExecutionNode:
    """只解析本人所属租户的节点。"""
    node = await db.scalar(
        select(ExecutionNode).where(
            ExecutionNode.id == identifier,
            ExecutionNode.user_id == user.id,
            ExecutionNode.tenant_id == user.tenant_id,
        )
    )
    if node is None:
        raise DataRightsError("EXECUTION_NODE_NOT_FOUND", 404)
    return node


async def list_nodes(db: AsyncSession, user: User, limit: int, offset: int) -> LocalNodePage:
    """按实际心跳列出设备、配对信息及本地记忆数量，不请求本机正文。"""
    query = select(ExecutionNode).where(
        ExecutionNode.user_id == user.id, ExecutionNode.tenant_id == user.tenant_id
    )
    total = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    nodes = list(
        await db.scalars(
            query.order_by(ExecutionNode.created_at.desc()).limit(limit).offset(offset)
        )
    )
    counts: dict[uuid.UUID | None, int] = {
        node_id: count
        for node_id, count in await db.execute(
            select(Memory.node_id, func.count())
            .where(
                Memory.user_id == user.id,
                Memory.tenant_id == user.tenant_id,
                Memory.storage_location == MemoryStorageLocation.local_node,
            )
            .group_by(Memory.node_id)
        )
    }
    cutoff = datetime.now(UTC) - timedelta(seconds=settings.execution_node_heartbeat_stale_seconds)
    items = []
    for node in nodes:
        online = (
            node.status == ExecutionNodeStatus.online
            and node.last_seen_at is not None
            and node.last_seen_at >= cutoff
        )
        protocol = node.policy.get("negotiated_protocol_version")
        allowed = node.policy.get("allowed_tools")
        items.append(
            LocalNodeResponse(
                id=node.id,
                name=node.name,
                platform=node.platform,
                app_version=node.app_version,
                protocol_version=protocol if isinstance(protocol, str) else None,
                required_protocol_version=settings.execution_node_protocol_version,
                status="online"
                if online
                else ("revoked" if node.status == ExecutionNodeStatus.revoked else "offline"),
                last_seen_at=node.last_seen_at,
                paired=node.public_key is not None,
                local_memory_count=counts.get(node.id, 0),
                can_purge=online
                and "memory.delete" in (node.capabilities or [])
                and isinstance(allowed, list)
                and "memory.delete" in allowed,
            )
        )
    return LocalNodePage(nodes=items, total=total, unassigned_memory_count=counts.get(None, 0))
