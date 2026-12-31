"""逐项删除真实数据与存储对象；节点清除必须先得到指定设备的确认。"""

import uuid

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import Select, delete, exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentModelCall, AgentRun, AgentRunStatus
from app.models.automation import Automation, WebhookEndpoint
from app.models.conversation import Conversation
from app.models.data_rights import DataJob
from app.models.file import File, MessageFile
from app.models.knowledge import IngestionJob, KnowledgeBase
from app.models.media_generation_task import MediaGenerationTask
from app.models.memory import Memory, MemoryStorageLocation
from app.models.message import Message
from app.models.skill import Skill
from app.models.tool_runtime import (
    Artifact,
    ExecutionNode,
    ToolExecution,
    ToolExecutionStatus,
)
from app.models.upload_session import FileUploadSession
from app.models.user import User
from app.services.governance import audit_service
from app.services.memory_service import delete_memory
from app.services.secret_store import DatabaseSecretStore, TenantSecretStore
from app.services.storage_service import storage
from app.services.tool_runtime_service import revoke_node

DELETE_CATEGORIES = (
    "memories",
    "automations",
    "knowledge",
    "skills",
    "runs",
    "conversations",
    "artifacts",
    "files",
    "account",
)
TERMINAL_RUNS = (AgentRunStatus.succeeded, AgentRunStatus.failed, AgentRunStatus.cancelled)
TERMINAL_TOOLS = (
    ToolExecutionStatus.succeeded,
    ToolExecutionStatus.failed,
    ToolExecutionStatus.cancelled,
)


class DataRightsError(RuntimeError):
    """可公开给用户的数据权利错误码，不保存内部异常文本。"""

    def __init__(self, code: str, status_code: int = 409) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


async def ensure_account_idle(db: AsyncSession, user: User) -> None:
    """存在未终结工作或上传时拒绝注销，避免删除后后台继续写入或产生副作用。"""
    queries = (
        select(AgentRun.id).where(
            AgentRun.user_id == user.id,
            AgentRun.tenant_id == user.tenant_id,
            AgentRun.status.not_in(TERMINAL_RUNS),
        ),
        select(ToolExecution.id).where(
            ToolExecution.user_id == user.id,
            ToolExecution.tenant_id == user.tenant_id,
            ToolExecution.status.not_in(TERMINAL_TOOLS),
        ),
        select(MediaGenerationTask.id).where(
            MediaGenerationTask.user_id == user.id,
            MediaGenerationTask.tenant_id == user.tenant_id,
            MediaGenerationTask.status.in_(["queued", "running"]),
        ),
        select(IngestionJob.id)
        .join(KnowledgeBase, IngestionJob.knowledge_base_id == KnowledgeBase.id)
        .where(
            KnowledgeBase.owner_id == user.id,
            KnowledgeBase.tenant_id == user.tenant_id,
            IngestionJob.status.in_(["pending", "running"]),
        ),
        select(FileUploadSession.id).where(
            FileUploadSession.user_id == user.id, FileUploadSession.status == "pending"
        ),
        select(AgentModelCall.id).where(
            AgentModelCall.user_id == user.id, AgentModelCall.settled.is_(False)
        ),
    )
    for query in queries:
        if await db.scalar(query.limit(1)) is not None:
            raise DataRightsError("DATA_WORK_IN_PROGRESS")


def target_ids(job: DataJob, category: str) -> Select[tuple[uuid.UUID]]:
    """仅选择请求时已存在的本人数据，注销则清空全部业务数据。"""
    owner, tenant = job.user_id, job.tenant_id
    cutoff = None if job.scope == "all_account" else job.created_at
    match category:
        case "memories":
            query = select(Memory.id).where(Memory.user_id == owner, Memory.tenant_id == tenant)
            if job.operation == "purge_local":
                query = query.where(
                    Memory.node_id == job.node_id,
                    Memory.storage_location == MemoryStorageLocation.local_node,
                )
            return query.where(Memory.created_at <= cutoff) if cutoff else query
        case "conversations":
            query = select(Conversation.id).where(
                Conversation.user_id == owner, Conversation.tenant_id == tenant
            )
            return query.where(Conversation.created_at <= cutoff) if cutoff else query
        case "runs":
            query = select(AgentRun.id).where(
                AgentRun.user_id == owner, AgentRun.tenant_id == tenant
            )
            return query.where(AgentRun.created_at <= cutoff) if cutoff else query
        case "knowledge":
            query = select(KnowledgeBase.id).where(
                KnowledgeBase.owner_id == owner, KnowledgeBase.tenant_id == tenant
            )
            return query.where(KnowledgeBase.created_at <= cutoff) if cutoff else query
        case "skills":
            query = select(Skill.id).where(Skill.user_id == owner, Skill.tenant_id == tenant)
            return query.where(Skill.created_at <= cutoff) if cutoff else query
        case "automations":
            query = select(Automation.id).where(
                Automation.user_id == owner, Automation.tenant_id == tenant
            )
            return query.where(Automation.created_at <= cutoff) if cutoff else query
        case "files":
            return select(File.id).where(File.user_id == owner, File.tenant_id == tenant)
        case "artifacts":
            return select(Artifact.id).where(
                Artifact.user_id == owner, Artifact.tenant_id == tenant
            )
        case "account":
            return select(User.id).where(User.id == owner, User.tenant_id == tenant)
        case _:
            raise DataRightsError("DATA_SCOPE_INVALID", 422)


async def delete_storage_object(key: str) -> None:
    """删除后回读确认；权限、网络失败均不能被当作对象不存在。"""
    try:
        await storage.purge_object(key)
        await storage.get_object(key)
    except FileNotFoundError:
        return
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in {"NoSuchKey", "NotFound", "404"}:
            return
        raise DataRightsError("DATA_STORAGE_UNAVAILABLE") from error
    except (BotoCoreError, OSError, ValueError) as error:
        raise DataRightsError("DATA_STORAGE_UNAVAILABLE") from error
    raise DataRightsError("DATA_STORAGE_DELETE_UNCONFIRMED")


async def delete_artifact_data(db: AsyncSession, artifact: Artifact) -> None:
    """先删除文件内容，再移除 Artifact 及其内联预览。"""
    await delete_storage_object(artifact.storage_key)
    await db.delete(artifact)
    await db.flush()


async def _delete_file(db: AsyncSession, file: File) -> None:
    shared = await db.scalar(
        select(File.id).where(File.s3_key == file.s3_key, File.id != file.id).limit(1)
    )
    if shared is None:
        await delete_storage_object(file.s3_key)
    await db.delete(file)
    await db.flush()


async def delete_conversation_data(db: AsyncSession, conversation: Conversation) -> None:
    """清除会话、消息、媒体文件和仅由该会话使用的附件。"""
    owner, tenant, identifier = conversation.user_id, conversation.tenant_id, conversation.id
    tasks = list(
        await db.scalars(
            select(MediaGenerationTask).where(
                MediaGenerationTask.conversation_id == identifier,
                MediaGenerationTask.user_id == owner,
                MediaGenerationTask.tenant_id == tenant,
            )
        )
    )
    if any(task.status in {"queued", "running"} for task in tasks):
        raise DataRightsError("DATA_WORK_IN_PROGRESS")
    if await db.scalar(
        select(AgentRun.id)
        .where(AgentRun.conversation_id == identifier, AgentRun.status.not_in(TERMINAL_RUNS))
        .limit(1)
    ):
        raise DataRightsError("DATA_WORK_IN_PROGRESS")
    attached = list(
        await db.scalars(
            select(File)
            .join(MessageFile, File.id == MessageFile.file_id)
            .join(Message, Message.id == MessageFile.message_id)
            .where(
                Message.conv_id == identifier,
                File.user_id == owner,
                File.tenant_id == tenant,
            )
            .distinct()
        )
    )
    for task in tasks:
        for key in (task.result_s3_key, task.result_poster_s3_key):
            if key:
                await delete_storage_object(key)
    for file in attached:
        in_other_conversation = await db.scalar(
            select(
                exists().where(
                    MessageFile.file_id == file.id,
                    MessageFile.message_id == Message.id,
                    Message.conv_id != identifier,
                )
            )
        )
        in_knowledge = await db.scalar(
            select(IngestionJob.id).where(IngestionJob.file_id == file.id).limit(1)
        )
        if not in_other_conversation and in_knowledge is None:
            await _delete_file(db, file)
    await db.delete(conversation)
    await db.flush()


async def _delete_knowledge(db: AsyncSession, base: KnowledgeBase) -> None:
    jobs = list(
        await db.scalars(select(IngestionJob).where(IngestionJob.knowledge_base_id == base.id))
    )
    if any(job.status in {"pending", "running"} for job in jobs):
        raise DataRightsError("DATA_WORK_IN_PROGRESS")
    files = {job.file_id for job in jobs if job.file_id is not None}
    # 删除来源会级联清除正文、分块、向量、入库记录与 ACL。
    await db.execute(delete(KnowledgeBase).where(KnowledgeBase.id == base.id))
    for identifier in files:
        file = await db.scalar(
            select(File).where(
                File.id == identifier,
                File.user_id == base.owner_id,
                File.tenant_id == base.tenant_id,
            )
        )
        if file is None:
            continue
        linked = await db.scalar(
            select(IngestionJob.id).where(IngestionJob.file_id == identifier).limit(1)
        )
        attached = await db.scalar(
            select(MessageFile.id).where(MessageFile.file_id == identifier).limit(1)
        )
        if linked is None and attached is None:
            await _delete_file(db, file)


async def delete_item(db: AsyncSession, job: DataJob, category: str, identifier: uuid.UUID) -> None:
    """消费一个已按用户和租户选出的对象；计费表和审计表完全不参与删除。"""
    match category:
        case "memories":
            await delete_memory(memory_id=identifier, user_id=job.user_id, db=db)
        case "conversations":
            conversation = await db.get(Conversation, identifier)
            if conversation is not None:
                await delete_conversation_data(db, conversation)
        case "knowledge":
            base = await db.get(KnowledgeBase, identifier)
            if base is not None:
                await _delete_knowledge(db, base)
        case "runs":
            run = await db.get(AgentRun, identifier)
            if run is not None:
                if run.status not in TERMINAL_RUNS:
                    raise DataRightsError("DATA_WORK_IN_PROGRESS")
                for artifact in await db.scalars(
                    select(Artifact).where(
                        Artifact.run_id == identifier,
                        Artifact.user_id == job.user_id,
                        Artifact.tenant_id == job.tenant_id,
                    )
                ):
                    await delete_artifact_data(db, artifact)
                await db.execute(delete(AgentRun).where(AgentRun.id == identifier))
        case "skills":
            await db.execute(
                update(Skill).where(Skill.id == identifier).values(current_version_id=None)
            )
            await db.execute(delete(Skill).where(Skill.id == identifier))
        case "automations":
            endpoint = await db.scalar(
                select(WebhookEndpoint).where(
                    WebhookEndpoint.automation_id == identifier,
                    WebhookEndpoint.tenant_id == job.tenant_id,
                )
            )
            if endpoint is not None:
                from sqlalchemy.ext.asyncio import async_sessionmaker

                secrets = TenantSecretStore(
                    DatabaseSecretStore(async_sessionmaker(db.bind, expire_on_commit=False))
                )
                await secrets.delete(job.user_id, endpoint.secret_ref)
            await db.execute(delete(Automation).where(Automation.id == identifier))
        case "artifacts":
            selected_artifact = await db.get(Artifact, identifier)
            if selected_artifact is not None:
                await delete_artifact_data(db, selected_artifact)
        case "files":
            file = await db.get(File, identifier)
            if file is not None:
                await _delete_file(db, file)
        case "account":
            user = await db.scalar(
                select(User)
                .where(User.id == identifier, User.tenant_id == job.tenant_id)
                .with_for_update()
            )
            if user is not None:
                await ensure_account_idle(db, user)
                await storage.purge_prefix(f"avatars/{user.id}/")
                for node in await db.scalars(
                    select(ExecutionNode).where(
                        ExecutionNode.user_id == user.id, ExecutionNode.tenant_id == user.tenant_id
                    )
                ):
                    await revoke_node(node, db)
                await audit_service.record(
                    db,
                    action="data.account_deleted",
                    actor=user,
                    resource_type="data_job",
                    resource_id=str(job.id),
                )
                # 删除已生成的副本，回执只保留元数据；不可变审计和账本保留原字节。
                await db.execute(
                    update(DataJob)
                    .where(
                        DataJob.user_id == user.id,
                        DataJob.tenant_id == user.tenant_id,
                        DataJob.operation == "export",
                    )
                    .values(payload=None)
                )
                await db.execute(delete(User).where(User.id == user.id))
        case _:
            raise DataRightsError("DATA_SCOPE_INVALID", 422)
    await db.flush()
