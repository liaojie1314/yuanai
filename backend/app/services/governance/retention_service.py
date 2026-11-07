"""周期消费用户保留期限，保留未过期数据和不可变的执行归属证据。"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import String, cast, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun, AgentStep, AgentStepKind
from app.models.conversation import Conversation
from app.models.data_rights import DataJob, DataRetention
from app.models.message import Message
from app.models.tool_runtime import Artifact, ToolExecution
from app.models.user import User
from app.services.governance.data_deletion import (
    TERMINAL_RUNS,
    TERMINAL_TOOLS,
    DataRightsError,
    delete_artifact_data,
    delete_conversation_data,
)

RETENTION_INTERVAL_SECONDS = 60


async def sweep_user_retention(
    db: AsyncSession,
    user: User,
    policy: DataRetention,
    *,
    now: datetime,
) -> None:
    """清除一个用户已过期的会话、截图、产物和工具正文，失败保留可重试状态。"""
    policy.last_error = None
    if policy.conversations_days is not None:
        cutoff = now - timedelta(days=policy.conversations_days)
        conversations = list(
            await db.scalars(
                select(Conversation)
                .where(
                    Conversation.user_id == user.id,
                    Conversation.tenant_id == user.tenant_id,
                    Conversation.updated_at <= cutoff,
                )
                .order_by(Conversation.updated_at)
                .limit(100)
            )
        )
        for conversation in conversations:
            try:
                await delete_conversation_data(db, conversation)
            except DataRightsError as error:
                policy.last_error = error.code
                continue
            await db.commit()
    expires = [Artifact.expires_at <= now]
    if policy.artifact_days is not None:
        expires.append(Artifact.created_at <= now - timedelta(days=policy.artifact_days))
    if policy.screenshot_days is not None:
        screenshot_executions = select(ToolExecution.id).where(
            ToolExecution.user_id == user.id,
            ToolExecution.tenant_id == user.tenant_id,
            ToolExecution.tool_name == "browser_screenshot",
        )
        expires.append(
            (Artifact.tool_execution_id.in_(screenshot_executions))
            & (Artifact.created_at <= now - timedelta(days=policy.screenshot_days))
        )
    artifacts = list(
        await db.scalars(
            select(Artifact)
            .where(
                Artifact.user_id == user.id,
                Artifact.tenant_id == user.tenant_id,
                or_(*expires),
            )
            .order_by(Artifact.created_at)
            .limit(100)
        )
    )
    for artifact in artifacts:
        try:
            await delete_artifact_data(db, artifact)
        except DataRightsError as error:
            policy.last_error = error.code
            continue
        await db.commit()
    if policy.tool_log_days is not None:
        cutoff = now - timedelta(days=policy.tool_log_days)
        terminal_runs = select(AgentRun.id).where(
            AgentRun.user_id == user.id,
            AgentRun.tenant_id == user.tenant_id,
            AgentRun.status.in_(TERMINAL_RUNS),
            AgentRun.finished_at <= cutoff,
        )
        await db.execute(
            update(ToolExecution)
            .where(
                ToolExecution.user_id == user.id,
                ToolExecution.tenant_id == user.tenant_id,
                ToolExecution.status.in_(TERMINAL_TOOLS),
                ToolExecution.finished_at <= cutoff,
                or_(ToolExecution.run_id.is_(None), ToolExecution.run_id.in_(terminal_runs)),
                or_(
                    ToolExecution.arguments_encrypted.is_not(None),
                    ToolExecution.result_summary.is_not(None),
                    ToolExecution.error_message.is_not(None),
                    cast(ToolExecution.arguments_preview, String).not_in(["null", "{}"]),
                    cast(ToolExecution.result_json, String).not_in(["null", "{}"]),
                ),
            )
            .values(
                arguments_encrypted=None,
                arguments_preview={},
                result_json=None,
                result_summary=None,
                error_message=None,
            )
        )
        await db.execute(
            update(AgentStep)
            .where(
                AgentStep.run_id.in_(terminal_runs),
                AgentStep.kind == AgentStepKind.tool,
            )
            .values(input_json=None, output_json=None, error_message=None)
        )
        await db.execute(
            update(Message)
            .where(
                Message.conv_id.in_(
                    select(AgentRun.conversation_id).where(AgentRun.id.in_(terminal_runs))
                ),
                Message.created_at <= cutoff,
            )
            .values(tool_calls=None)
        )
    policy.last_swept_at = now
    await db.commit()


async def sweep_retentions(db: AsyncSession, *, now: datetime | None = None) -> None:
    """由 API 生命周期定期执行；活跃数据任务与保留清理不同时修改同一用户。"""
    current = now or datetime.now(UTC)
    due = current - timedelta(seconds=RETENTION_INTERVAL_SECONDS)
    busy_users = select(DataJob.user_id).where(DataJob.status.in_(["pending", "running"]))
    policies = list(
        await db.scalars(
            select(DataRetention)
            .where(
                or_(DataRetention.last_swept_at.is_(None), DataRetention.last_swept_at <= due),
                DataRetention.user_id.not_in(busy_users),
            )
            .order_by(DataRetention.last_swept_at.asc().nulls_first())
            .limit(100)
        )
    )
    for policy in policies:
        user = await db.scalar(
            select(User).where(User.id == policy.user_id, User.tenant_id == policy.tenant_id)
        )
        if user is not None:
            await sweep_user_retention(db, user, policy, now=current)
    # 未设置用户策略的单件 expires_at 仍有真实消费者。
    artifacts = list(
        await db.scalars(
            select(Artifact)
            .where(
                Artifact.expires_at <= current,
                Artifact.user_id.not_in(busy_users),
            )
            .order_by(Artifact.expires_at)
            .limit(100)
        )
    )
    for artifact in artifacts:
        await delete_artifact_data(db, artifact)
        await db.commit()
