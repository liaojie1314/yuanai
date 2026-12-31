"""按白名单生成七类数据快照；本机正文和认证凭据不进入导出包。"""

import uuid
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun, AgentStep
from app.models.audit import AuditEvent
from app.models.automation import Automation, AutomationTrigger
from app.models.conversation import Conversation
from app.models.data_rights import DataJob
from app.models.knowledge import KnowledgeBase, KnowledgeDocument, KnowledgeSource
from app.models.memory import Memory
from app.models.message import Message
from app.models.skill import Skill, SkillInstallation, SkillVersion

EXPORT_CATEGORIES = (
    "conversations",
    "runs",
    "memories",
    "knowledge",
    "skills",
    "automations",
    "audit",
)


def _json_value(value: object) -> object:
    if isinstance(value, (uuid.UUID, Decimal)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value


async def _rows(db: AsyncSession, query: Select[Any]) -> list[dict[str, object]]:
    return [
        {key: _json_value(value) for key, value in row.items()}
        for row in (await db.execute(query)).mappings()
    ]


async def export_category(db: AsyncSession, job: DataJob, category: str) -> dict[str, object]:
    """输出一个完整类别，所有子表通过归属父表过滤且仅投影允许字段。"""
    user_id, tenant_id, cutoff = job.user_id, job.tenant_id, job.created_at
    conversations = select(Conversation.id).where(
        Conversation.user_id == user_id,
        Conversation.tenant_id == tenant_id,
        Conversation.created_at <= cutoff,
    )
    runs = select(AgentRun.id).where(
        AgentRun.user_id == user_id,
        AgentRun.tenant_id == tenant_id,
        AgentRun.created_at <= cutoff,
    )
    bases = select(KnowledgeBase.id).where(
        KnowledgeBase.owner_id == user_id,
        KnowledgeBase.tenant_id == tenant_id,
        KnowledgeBase.created_at <= cutoff,
    )
    skills = select(Skill.id).where(
        Skill.user_id == user_id,
        Skill.tenant_id == tenant_id,
        Skill.created_at <= cutoff,
    )
    automations = select(Automation.id).where(
        Automation.user_id == user_id,
        Automation.tenant_id == tenant_id,
        Automation.created_at <= cutoff,
    )
    if category == "conversations":
        return {
            "conversations": await _rows(
                db,
                select(
                    Conversation.id,
                    Conversation.title,
                    Conversation.model,
                    Conversation.assistant_id,
                    Conversation.created_at,
                    Conversation.last_message_at,
                ).where(Conversation.id.in_(conversations)),
            ),
            "messages": await _rows(
                db,
                select(
                    Message.id,
                    Message.conv_id,
                    Message.role,
                    Message.content,
                    Message.thinking_content,
                    Message.model,
                    Message.tokens_used,
                    Message.created_at,
                ).where(Message.conv_id.in_(conversations), Message.created_at <= cutoff),
            ),
        }
    if category == "runs":
        return {
            "runs": await _rows(
                db,
                select(
                    AgentRun.id,
                    AgentRun.assistant_id,
                    AgentRun.conversation_id,
                    AgentRun.model,
                    AgentRun.requested_model,
                    AgentRun.status,
                    AgentRun.created_at,
                    AgentRun.started_at,
                    AgentRun.finished_at,
                    AgentRun.error_code,
                ).where(AgentRun.id.in_(runs)),
            ),
            "steps": await _rows(
                db,
                select(
                    AgentStep.id,
                    AgentStep.run_id,
                    AgentStep.sequence,
                    AgentStep.kind,
                    AgentStep.status,
                    AgentStep.started_at,
                    AgentStep.finished_at,
                ).where(AgentStep.run_id.in_(runs)),
            ),
        }
    if category == "memories":
        memories = await _rows(
            db,
            select(
                Memory.id,
                Memory.assistant_id,
                Memory.memory_type,
                Memory.content,
                Memory.structured_data,
                Memory.source_type,
                Memory.source_id,
                Memory.source_excerpt,
                Memory.confidence,
                Memory.sensitivity,
                Memory.storage_location,
                Memory.node_id,
                Memory.status,
                Memory.created_at,
                Memory.updated_at,
            ).where(
                Memory.user_id == user_id,
                Memory.tenant_id == tenant_id,
                Memory.created_at <= cutoff,
            ),
        )
        for memory in memories:
            if memory["storage_location"] == "local_node":
                memory["content"] = None
                memory["structured_data"] = None
                memory["source_excerpt"] = None
        return {"items": memories, "local_bodies_included": False}
    if category == "knowledge":
        sources = select(KnowledgeSource.id).where(
            KnowledgeSource.knowledge_base_id.in_(bases),
            KnowledgeSource.tenant_id == tenant_id,
            KnowledgeSource.created_at <= cutoff,
        )
        return {
            "bases": await _rows(
                db,
                select(KnowledgeBase.id, KnowledgeBase.name, KnowledgeBase.created_at).where(
                    KnowledgeBase.id.in_(bases)
                ),
            ),
            "sources": await _rows(
                db,
                select(
                    KnowledgeSource.id,
                    KnowledgeSource.knowledge_base_id,
                    KnowledgeSource.name,
                    KnowledgeSource.source_type,
                    KnowledgeSource.created_at,
                ).where(KnowledgeSource.id.in_(sources)),
            ),
            "documents": await _rows(
                db,
                select(
                    KnowledgeDocument.id,
                    KnowledgeDocument.source_id,
                    KnowledgeDocument.version,
                    KnowledgeDocument.content_hash,
                    KnowledgeDocument.status,
                    KnowledgeDocument.created_at,
                ).where(
                    KnowledgeDocument.source_id.in_(sources), KnowledgeDocument.created_at <= cutoff
                ),
            ),
        }
    if category == "skills":
        return {
            "skills": await _rows(
                db,
                select(
                    Skill.id,
                    Skill.slug,
                    Skill.name,
                    Skill.description,
                    Skill.current_version_id,
                    Skill.created_at,
                ).where(Skill.id.in_(skills)),
            ),
            "versions": await _rows(
                db,
                select(
                    SkillVersion.id,
                    SkillVersion.skill_id,
                    SkillVersion.version,
                    SkillVersion.manifest_text,
                    SkillVersion.skill_md,
                    SkillVersion.required_tools,
                    SkillVersion.status,
                    SkillVersion.created_at,
                ).where(SkillVersion.skill_id.in_(skills), SkillVersion.created_at <= cutoff),
            ),
            "installations": await _rows(
                db,
                select(
                    SkillInstallation.id,
                    SkillInstallation.skill_id,
                    SkillInstallation.scope,
                    SkillInstallation.assistant_id,
                ).where(
                    SkillInstallation.user_id == user_id,
                    SkillInstallation.skill_id.in_(skills),
                    SkillInstallation.created_at <= cutoff,
                ),
            ),
        }
    if category == "automations":
        return {
            "automations": await _rows(
                db,
                select(
                    Automation.id,
                    Automation.name,
                    Automation.assistant_id,
                    Automation.goal,
                    Automation.model,
                    Automation.timezone,
                    Automation.status,
                    Automation.budget_per_run_cny,
                    Automation.budget_daily_cny,
                    Automation.budget_monthly_cny,
                    Automation.created_at,
                ).where(Automation.id.in_(automations)),
            ),
            "triggers": await _rows(
                db,
                select(
                    AutomationTrigger.automation_id,
                    AutomationTrigger.trigger_type,
                    AutomationTrigger.cron_expression,
                    AutomationTrigger.scheduled_at,
                    AutomationTrigger.next_run_at,
                ).where(AutomationTrigger.automation_id.in_(automations)),
            ),
        }
    if category == "audit":
        return {
            "events": await _rows(
                db,
                select(
                    AuditEvent.id,
                    AuditEvent.occurred_at,
                    AuditEvent.action,
                    AuditEvent.resource_type,
                    AuditEvent.resource_id,
                    AuditEvent.outcome,
                ).where(
                    AuditEvent.actor_user_id == user_id,
                    AuditEvent.tenant_id == tenant_id,
                    AuditEvent.occurred_at <= cutoff,
                ),
            )
        }
    raise ValueError("DATA_EXPORT_CATEGORY_INVALID")
