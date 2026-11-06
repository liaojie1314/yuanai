"""策略管理只追加新版本，校验层级归属并沿用运行时规则消费者。"""

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.assistant import Assistant
from app.models.policy import PolicyScope, PolicyVersion
from app.models.tenant import Tenant
from app.models.user import User
from app.schemas.admin_policies import AdminPolicyPage, AdminPolicyVersion, PolicyPublishRequest
from app.services.governance import audit_service, policy_service


def _view(version: PolicyVersion) -> AdminPolicyVersion:
    return AdminPolicyVersion(
        id=version.id,
        scope=PolicyScope(version.scope),
        tenant_id=version.tenant_id,
        user_id=version.user_id,
        assistant_id=version.assistant_id,
        rules=version.rules,
        version=version.version,
        created_at=version.created_at.isoformat(),
    )


async def list_versions(
    db: AsyncSession, scope: PolicyScope | None, limit: int, offset: int
) -> AdminPolicyPage:
    """分页读取历史版本，调用方可按层级过滤。"""
    statement = select(PolicyVersion)
    if scope is not None:
        statement = statement.where(PolicyVersion.scope == scope.value)
    total = await db.scalar(select(func.count()).select_from(statement.subquery()))
    versions = await db.scalars(
        statement.order_by(PolicyVersion.id.desc()).limit(limit).offset(offset)
    )
    return AdminPolicyPage(versions=[_view(version) for version in versions], total=int(total or 0))


async def _validate_subject(db: AsyncSession, request: PolicyPublishRequest) -> None:
    scope = request.scope
    keys = (request.tenant_id, request.user_id, request.assistant_id)
    expected = {
        PolicyScope.platform: (False, False, False),
        PolicyScope.tenant: (True, False, False),
        PolicyScope.user: (True, True, False),
        PolicyScope.assistant: (True, True, True),
    }[scope]
    if tuple(value is not None for value in keys) != expected:
        raise HTTPException(
            422, {"code": "POLICY_SCOPE_INVALID", "message": "策略作用域与主体字段不匹配"}
        )
    if request.tenant_id is not None and await db.get(Tenant, request.tenant_id) is None:
        raise HTTPException(404, {"code": "POLICY_SUBJECT_NOT_FOUND", "message": "策略主体不存在"})
    if request.user_id is not None:
        user = await db.get(User, request.user_id)
        if user is None or user.tenant_id != request.tenant_id:
            raise HTTPException(
                404, {"code": "POLICY_SUBJECT_NOT_FOUND", "message": "策略主体不存在"}
            )
    if request.assistant_id is not None:
        assistant = await db.get(Assistant, request.assistant_id)
        if (
            assistant is None
            or assistant.user_id != request.user_id
            or assistant.tenant_id != request.tenant_id
        ):
            raise HTTPException(
                404, {"code": "POLICY_SUBJECT_NOT_FOUND", "message": "策略主体不存在"}
            )


async def publish_version(
    db: AsyncSession, actor: User, request: PolicyPublishRequest
) -> AdminPolicyVersion:
    """按作用域串行分配版本号，避免 NULL 主体绕过唯一索引。"""
    await _validate_subject(db, request)
    namespace = ":".join(
        str(value)
        for value in (request.scope, request.tenant_id, request.user_id, request.assistant_id)
    )
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:namespace, 0))"),
        {"namespace": namespace},
    )
    previous = await policy_service.latest_version(
        db, request.scope, request.tenant_id, request.user_id, request.assistant_id
    )
    version = PolicyVersion(
        scope=request.scope.value,
        tenant_id=request.tenant_id,
        user_id=request.user_id,
        assistant_id=request.assistant_id,
        rules=request.rules,
        version=previous.version + 1 if previous else 1,
        created_by=str(actor.id),
    )
    db.add(version)
    await db.flush()
    await audit_service.record(
        db,
        action="admin.policy.publish",
        actor=actor,
        tenant_id=request.tenant_id,
        resource_type="policy_version",
        resource_id=str(version.id),
        detail={"scope": request.scope.value, "version": version.version},
    )
    await db.commit()
    return _view(version)
