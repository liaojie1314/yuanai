"""运营紧急请求读取范围由申请人和批准权限共同决定。"""

from datetime import UTC, datetime

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.break_glass import BreakGlassRequest, BreakGlassStatus
from app.models.user import User
from app.schemas.admin_break_glass import AdminBreakGlassItem, AdminBreakGlassPage
from app.services.governance.break_glass_service import USER_GRANT_TICKET
from app.services.governance.rbac_service import has_permission


async def list_requests(
    db: AsyncSession, actor: User, status: BreakGlassStatus | None, limit: int, offset: int
) -> AdminBreakGlassPage:
    """请求人只读自己工单，安全批准人可审阅全部紧急工单，排除用户主动授权。"""
    now = datetime.now(UTC)
    target = aliased(User)
    requester = aliased(User)
    effective_status = case(
        (
            (BreakGlassRequest.status == BreakGlassStatus.approved)
            & (BreakGlassRequest.expires_at <= now),
            "expired",
        ),
        else_=BreakGlassRequest.status,
    )
    statement = (
        select(BreakGlassRequest, target.username, requester.username, effective_status)
        .join(target, target.id == BreakGlassRequest.target_user_id)
        .join(requester, requester.id == BreakGlassRequest.requested_by)
        .where(BreakGlassRequest.run_id.is_(None), BreakGlassRequest.ticket != USER_GRANT_TICKET)
    )
    if not has_permission(actor.role, "admin.break_glass:approve"):
        statement = statement.where(BreakGlassRequest.requested_by == actor.id)
    if status is not None:
        statement = statement.where(effective_status == str(status))
    total = int(
        (await db.execute(select(func.count()).select_from(statement.subquery()))).scalar_one()
    )
    rows = (
        await db.execute(
            statement.order_by(BreakGlassRequest.created_at.desc(), BreakGlassRequest.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return AdminBreakGlassPage(
        total=total,
        requests=[
            AdminBreakGlassItem(
                id=row.id,
                target_user_id=row.target_user_id,
                requested_by=row.requested_by,
                target_label=target_name,
                requester_label=requester_name,
                ticket=row.ticket,
                reason=row.reason,
                fields=list(row.fields or []),
                duration_minutes=row.duration_minutes,
                run_id=row.run_id,
                expires_at=row.expires_at,
                status=str(current_status),
                approved_by=row.approved_by,
                decided_at=row.decided_at,
                mfa_verified=row.mfa_verified,
                created_at=row.created_at,
            )
            for row, target_name, requester_name, current_status in rows
        ],
    )
