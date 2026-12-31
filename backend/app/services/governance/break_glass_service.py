"""break-glass 紧急访问窗口与用户主动诊断授权服务。

两条授权通道共用同一张请求表与同一个消费出口：运营发起、安全管理员
TOTP 二次认证批准的紧急窗口，以及用户本人针对单个 Run 的主动授权。
默认路径是用户主动授权；紧急窗口仅在其不可用时使用，全部动作都进审计。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun
from app.models.break_glass import BreakGlassRequest, BreakGlassStatus
from app.models.safety_event import SafetySeverity
from app.models.user import User
from app.services.governance import audit_service, flag_service, mfa_service
from app.services.governance.rbac_service import has_permission
from app.services.push_service import send_to_user

# 诊断端点可被授权放开的字段白名单；清单之外的请求直接拒绝
DIAGNOSTIC_FIELDS: frozenset[str] = frozenset({"arguments"})
# 用户主动授权通道没有外部工单，工单号固定取该占位值
USER_GRANT_TICKET = "user-grant"


class BreakGlassError(ValueError):
    """break-glass 流程错误；code 取 BREAK_GLASS_FORBIDDEN / BREAK_GLASS_STATE 等。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _validate_fields(fields: list[str]) -> list[str]:
    """校验诊断字段清单：非空、全部在白名单内，去重保序。"""

    if not fields or any(field not in DIAGNOSTIC_FIELDS for field in fields):
        raise BreakGlassError("BREAK_GLASS_FIELD_UNKNOWN", "诊断字段必须在白名单内且不为空")
    return list(dict.fromkeys(fields))


def _validate_duration(duration_minutes: int) -> None:
    """窗口时长必须为正整数，避免零时长或负时长窗口被意外创建。"""

    if not 1 <= duration_minutes <= 60:
        raise BreakGlassError("BREAK_GLASS_DURATION_INVALID", "窗口时长必须为 1 到 60 分钟")


async def request_break_glass(
    db: AsyncSession,
    *,
    target_user_id: uuid.UUID,
    requested_by: User,
    ticket: str,
    reason: str,
    fields: list[str],
    duration_minutes: int,
) -> BreakGlassRequest:
    """发起紧急访问请求：落 pending 行并写 break_glass.request 审计。"""

    clean_fields = _validate_fields(fields)
    _validate_duration(duration_minutes)
    if not has_permission(requested_by.role, "admin.break_glass:request"):
        raise BreakGlassError("BREAK_GLASS_FORBIDDEN", "无权发起紧急诊断授权")
    if not ticket.strip() or len(ticket.strip()) > 64 or not reason.strip():
        raise BreakGlassError("BREAK_GLASS_STATE", "工单与原因不能为空，工单至多 64 字符")
    if await db.get(User, target_user_id) is None:
        raise BreakGlassError("BREAK_GLASS_NOT_FOUND", "目标用户不存在")
    req = BreakGlassRequest(
        target_user_id=target_user_id,
        requested_by=requested_by.id,
        ticket=ticket.strip(),
        reason=reason.strip(),
        fields=clean_fields,
        duration_minutes=duration_minutes,
        status=BreakGlassStatus.pending,
    )
    db.add(req)
    await db.flush()
    await audit_service.record(
        db,
        action="break_glass.request",
        actor=requested_by,
        resource_type="break_glass_request",
        resource_id=str(req.id),
        detail={
            "target_user_id": str(target_user_id),
            "ticket": ticket,
            "fields": clean_fields,
            "duration_minutes": duration_minutes,
        },
    )
    _queue_notification(db, req)
    return req


async def approve(
    db: AsyncSession, req: BreakGlassRequest, approver: User, totp_code: str
) -> BreakGlassRequest:
    """安全管理员携带有效 TOTP 码批准请求，开启限时窗口。

    角色不符拒绝、状态非 pending 拒绝、TOTP 校验复用 mfa_service（含防重放）；
    批准后写审计与安全事件，并尽力推送通知目标用户（失败不阻断开窗）。
    """

    if not has_permission(approver.role, "admin.break_glass:approve"):
        raise BreakGlassError("BREAK_GLASS_FORBIDDEN", "仅安全管理员可批准 break-glass 窗口")
    await db.refresh(req, with_for_update=True)
    if req.requested_by == approver.id:
        raise BreakGlassError("BREAK_GLASS_FORBIDDEN", "请求者不能批准自己的诊断请求")
    if req.status != BreakGlassStatus.pending:
        raise BreakGlassError("BREAK_GLASS_STATE", "该请求不在待审批状态")
    _validate_duration(req.duration_minutes)
    await mfa_service.verify_totp(db, approver, totp_code)
    now = datetime.now(UTC)
    req.status = BreakGlassStatus.approved
    req.approved_by = approver.id
    req.decided_at = now
    req.expires_at = now + timedelta(minutes=req.duration_minutes)
    req.mfa_verified = True
    await db.flush()
    await audit_service.record(
        db,
        action="break_glass.approve",
        actor=approver,
        resource_type="break_glass_request",
        resource_id=str(req.id),
        detail={
            "target_user_id": str(req.target_user_id),
            "ticket": req.ticket,
            "fields": req.fields,
            "duration_minutes": req.duration_minutes,
        },
    )
    await flag_service.record_safety_event(
        db,
        kind="break_glass.approve",
        severity=SafetySeverity.warning,
        user_id=req.target_user_id,
        tenant_id=approver.tenant_id,
        subject_type="break_glass_request",
        subject_id=str(req.id),
        detail={"ticket": req.ticket, "fields": req.fields},
    )
    await audit_service.record(
        db,
        action="diagnostics.start",
        actor=approver,
        resource_type="break_glass_request",
        resource_id=str(req.id),
        detail={"fields": req.fields},
    )
    _queue_notification(db, req)
    return req


def _queue_notification(db: AsyncSession, req: BreakGlassRequest) -> None:
    pending = db.info.setdefault("diagnostic_notifications", {})
    pending[req.id] = (req.target_user_id, req.ticket, str(req.status))


async def commit_and_notify(db: AsyncSession, req: BreakGlassRequest | None = None) -> None:
    """先提交授权与审计，再通知用户，避免已收到通知但事务失败。"""

    await db.commit()
    if req is not None:
        await db.refresh(req)
    pending = db.info.pop("diagnostic_notifications", {})
    for user_id, ticket, state in pending.values():
        try:
            await send_to_user(
                db,
                user_id,
                {
                    "title": "诊断授权窗口",
                    "body": f"诊断授权状态：{state}（工单 {ticket}）",
                },
            )
            await db.commit()
        except Exception:  # noqa: BLE001 - 通知不可阻断已提交的授权
            await db.rollback()


async def revoke(db: AsyncSession, req: BreakGlassRequest, actor: User) -> BreakGlassRequest:
    """撤销待审批或生效中的窗口并写 break_glass.revoke 审计。"""

    await db.refresh(req, with_for_update=True)
    if actor.id != req.target_user_id and not has_permission(
        actor.role, "admin.break_glass:approve"
    ):
        raise BreakGlassError("BREAK_GLASS_FORBIDDEN", "无权撤销诊断授权")
    if req.status not in (BreakGlassStatus.pending, BreakGlassStatus.approved):
        raise BreakGlassError("BREAK_GLASS_STATE", "该请求不在可撤销状态")
    previous_status = req.status
    req.status = BreakGlassStatus.revoked
    req.decided_at = datetime.now(UTC)
    await db.flush()
    await audit_service.record(
        db,
        action="break_glass.revoke",
        actor=actor,
        resource_type="break_glass_request",
        resource_id=str(req.id),
        detail={"ticket": req.ticket, "previous_status": str(previous_status)},
    )
    if previous_status == BreakGlassStatus.approved:
        await audit_service.record(
            db,
            action="diagnostics.end",
            actor=actor,
            resource_type="break_glass_request",
            resource_id=str(req.id),
            detail={"reason": "revoked"},
        )
    _queue_notification(db, req)
    return req


async def active_window(
    db: AsyncSession,
    target_user_id: uuid.UUID,
    *,
    requested_by: uuid.UUID | None = None,
) -> BreakGlassRequest | None:
    """返回目标用户当前生效的紧急窗口；过期行顺手置为 expired 并写审计。"""

    rows = (
        await db.scalars(
            select(BreakGlassRequest)
            .where(
                BreakGlassRequest.target_user_id == target_user_id,
                BreakGlassRequest.status == BreakGlassStatus.approved,
                # 用户主动授权行带 run_id，不属于紧急窗口
                BreakGlassRequest.run_id.is_(None),
            )
            .order_by(BreakGlassRequest.created_at.desc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).all()
    now = datetime.now(UTC)
    valid: BreakGlassRequest | None = None
    for row in rows:
        if row.expires_at is not None and row.expires_at <= now:
            await _mark_expired(db, row)
        elif (
            row.expires_at is not None
            and valid is None
            and (requested_by is None or row.requested_by == requested_by)
        ):
            valid = row
    await db.flush()
    return valid


async def active_user_grant(
    db: AsyncSession, user_id: uuid.UUID, run_id: uuid.UUID
) -> BreakGlassRequest | None:
    """返回用户对指定 Run 的有效主动授权；过期行顺手置为 expired 并写审计。"""

    row = await db.scalar(
        select(BreakGlassRequest)
        .where(
            BreakGlassRequest.target_user_id == user_id,
            BreakGlassRequest.run_id == run_id,
            BreakGlassRequest.status == BreakGlassStatus.approved,
        )
        .order_by(BreakGlassRequest.created_at.desc())
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        return None
    now = datetime.now(UTC)
    if row.expires_at is None or row.expires_at <= now:
        await _mark_expired(db, row)
        await db.flush()
        return None
    return row


async def _mark_expired(db: AsyncSession, row: BreakGlassRequest) -> None:
    """把过期窗口置为 expired 并写审计（系统动作，无操作者）。"""

    row.status = BreakGlassStatus.expired
    await audit_service.record(
        db,
        action="break_glass.expire",
        resource_type="break_glass_request",
        resource_id=str(row.id),
        detail={
            "ticket": row.ticket,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        },
    )
    await audit_service.record(
        db,
        action="diagnostics.end",
        resource_type="break_glass_request",
        resource_id=str(row.id),
        detail={"reason": "expired"},
    )
    _queue_notification(db, row)


async def user_grant(
    db: AsyncSession,
    user: User,
    *,
    run_id: uuid.UUID,
    fields: list[str],
    duration_minutes: int,
) -> BreakGlassRequest:
    """用户主动为单个 Run 授予诊断窗口：直接生效并写 diagnostics.grant 审计。

    这是诊断内容的默认授权路径；与紧急窗口共用同一消费出口。
    """

    clean_fields = _validate_fields(fields)
    _validate_duration(duration_minutes)
    # 用户行还保证首个授权的并发创建串行化，此时授权表可能没有可锁的行。
    await db.refresh(user, with_for_update=True)
    owned = await db.scalar(
        select(AgentRun.id).where(
            AgentRun.id == run_id,
            AgentRun.user_id == user.id,
            AgentRun.tenant_id == user.tenant_id,
        )
    )
    if owned is None:
        raise BreakGlassError("AGENT_RUN_NOT_FOUND", "Run 不存在")
    existing = await active_user_grant(db, user.id, run_id)
    if existing is not None:
        raise BreakGlassError("BREAK_GLASS_STATE", "该 Run 已存在有效诊断授权，请先撤销")
    now = datetime.now(UTC)
    req = BreakGlassRequest(
        target_user_id=user.id,
        requested_by=user.id,
        ticket=USER_GRANT_TICKET,
        reason="用户主动授权诊断",
        fields=clean_fields,
        duration_minutes=duration_minutes,
        run_id=run_id,
        status=BreakGlassStatus.approved,
        decided_at=now,
        expires_at=now + timedelta(minutes=duration_minutes),
    )
    db.add(req)
    await db.flush()
    await audit_service.record(
        db,
        action="diagnostics.grant",
        actor=user,
        resource_type="break_glass_request",
        resource_id=str(req.id),
        detail={
            "run_id": str(run_id),
            "fields": clean_fields,
            "duration_minutes": duration_minutes,
        },
    )
    await audit_service.record(
        db,
        action="diagnostics.start",
        actor=user,
        resource_type="break_glass_request",
        resource_id=str(req.id),
        detail={"fields": clean_fields},
    )
    _queue_notification(db, req)
    return req


async def get_request(db: AsyncSession, request_id: uuid.UUID) -> BreakGlassRequest | None:
    """读取诊断请求，权限由业务动作或外层 API 依赖验证。"""
    return await db.get(BreakGlassRequest, request_id)


async def get_owned_request(
    db: AsyncSession,
    request_id: uuid.UUID,
    user: User,
) -> BreakGlassRequest | None:
    """用户自助动作严格只定位自己的授权。"""
    row: BreakGlassRequest | None = await db.scalar(
        select(BreakGlassRequest).where(
            BreakGlassRequest.id == request_id,
            BreakGlassRequest.target_user_id == user.id,
        )
    )
    return row


async def diagnostic_allowed_fields(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
    actor: User,
) -> set[str]:
    """诊断端点的统一消费出口：紧急窗口与用户主动授权字段的并集。

    返回集合之外的诊断字段一律保持哈希，两条通道任一命中即可。
    """

    allowed: set[str] = set()
    if not has_permission(actor.role, "diag.run:read"):
        raise BreakGlassError("BREAK_GLASS_FORBIDDEN", "无权读取诊断")
    window = await active_window(db, user_id, requested_by=actor.id)
    if window is not None:
        allowed.update(window.fields or [])
    grant = await active_user_grant(db, user_id, run_id)
    if grant is not None:
        allowed.update(grant.fields or [])
    allowed &= DIAGNOSTIC_FIELDS
    db.info["diagnostic_content_expires_at"] = (
        min(
            (
                row.expires_at
                for row in (window, grant)
                if row is not None and row.expires_at is not None
            ),
            default=None,
        )
        if allowed
        else None
    )
    if allowed:
        await audit_service.record(
            db,
            action="diagnostics.read",
            actor=actor,
            resource_type="agent_run",
            resource_id=str(run_id),
            detail={
                "grants": [str(row.id) for row in (window, grant) if row is not None],
                "fields": sorted(allowed),
            },
        )
    return allowed


async def deny(db: AsyncSession, req: BreakGlassRequest, actor: User) -> BreakGlassRequest:
    """有审批权限的角色拒绝待审批请求，保留不可变审计。"""
    await db.refresh(req, with_for_update=True)
    if not has_permission(actor.role, "admin.break_glass:approve"):
        raise BreakGlassError("BREAK_GLASS_FORBIDDEN", "无权决定诊断请求")
    if req.status != BreakGlassStatus.pending:
        raise BreakGlassError("BREAK_GLASS_STATE", "该请求不在待审批状态")
    req.status = BreakGlassStatus.denied
    req.approved_by = actor.id
    req.decided_at = datetime.now(UTC)
    await audit_service.record(
        db,
        action="break_glass.deny",
        actor=actor,
        resource_type="break_glass_request",
        resource_id=str(req.id),
        detail={"target_user_id": str(req.target_user_id)},
    )
    _queue_notification(db, req)
    return req
