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

from app.models.break_glass import BreakGlassRequest, BreakGlassStatus
from app.models.safety_event import SafetySeverity
from app.models.user import User
from app.services.governance import audit_service, flag_service, mfa_service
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

    if duration_minutes <= 0:
        raise BreakGlassError("BREAK_GLASS_DURATION_INVALID", "窗口时长必须为正整数")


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
    req = BreakGlassRequest(
        target_user_id=target_user_id,
        requested_by=requested_by.id,
        ticket=ticket,
        reason=reason,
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
    return req


async def approve(
    db: AsyncSession, req: BreakGlassRequest, approver: User, totp_code: str
) -> BreakGlassRequest:
    """安全管理员携带有效 TOTP 码批准请求，开启限时窗口。

    角色不符拒绝、状态非 pending 拒绝、TOTP 校验复用 mfa_service（含防重放）；
    批准后写审计与安全事件，并尽力推送通知目标用户（失败不阻断开窗）。
    """

    if approver.role != "security_admin":
        raise BreakGlassError("BREAK_GLASS_FORBIDDEN", "仅安全管理员可批准 break-glass 窗口")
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
    await _notify_target(db, req)
    return req


async def _notify_target(db: AsyncSession, req: BreakGlassRequest) -> None:
    """尽力向目标用户推送窗口通知；推送服务的异常一律就地吞掉。"""

    try:
        await send_to_user(
            db,
            req.target_user_id,
            {
                "title": "诊断授权窗口",
                "body": f"针对你账号的诊断窗口已开启（工单 {req.ticket}），限时 "
                f"{req.duration_minutes} 分钟",
            },
        )
    except Exception:  # noqa: BLE001 - 通知是尽力而为，不阻断开窗事务
        return


async def revoke(db: AsyncSession, req: BreakGlassRequest, actor: User) -> BreakGlassRequest:
    """撤销待审批或生效中的窗口并写 break_glass.revoke 审计。"""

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
        detail={"ticket": req.ticket, "previous_status": previous_status.value},
    )
    return req


async def active_window(
    db: AsyncSession, target_user_id: uuid.UUID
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
        )
    ).all()
    now = datetime.now(UTC)
    valid: BreakGlassRequest | None = None
    for row in rows:
        if row.expires_at is not None and row.expires_at <= now:
            await _mark_expired(db, row)
        elif valid is None:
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
    )
    if row is None:
        return None
    now = datetime.now(UTC)
    if row.expires_at is not None and row.expires_at <= now:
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
    return req


async def diagnostic_allowed_fields(
    db: AsyncSession, *, user_id: uuid.UUID, run_id: uuid.UUID
) -> set[str]:
    """诊断端点的统一消费出口：紧急窗口与用户主动授权字段的并集。

    返回集合之外的诊断字段一律保持哈希，两条通道任一命中即可。
    """

    allowed: set[str] = set()
    window = await active_window(db, user_id)
    if window is not None:
        allowed.update(window.fields or [])
    grant = await active_user_grant(db, user_id, run_id)
    if grant is not None:
        allowed.update(grant.fields or [])
    return allowed & DIAGNOSTIC_FIELDS
