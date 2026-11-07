"""将个人用量按预算窗口投影为可分页的用户响应。"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.schemas.me_usage import MeUsageResponse, UsageBreakdown, UsageGroup, UsagePeriod
from app.services.governance import budget_service, usage_queries


async def get_usage(
    db: AsyncSession,
    user: User,
    period: UsagePeriod,
    group_by: UsageGroup,
    limit: int,
    offset: int,
) -> MeUsageResponse:
    """复用账本查询，历史费用不随业务记录删除而消失。"""
    since = (
        budget_service.default_day_start()
        if period == "today"
        else budget_service.default_month_start()
    )
    totals = await usage_queries.user_usage(db, user, since)
    statement = usage_queries.cost_breakdown_query(since, group_by, user=user)
    total = await db.scalar(select(func.count()).select_from(statement.subquery()))
    rows = (
        await db.execute(
            statement.order_by(
                statement.selected_columns.cost_cny.desc(), statement.selected_columns.key.asc()
            )
            .limit(limit)
            .offset(offset)
        )
    ).mappings()
    return MeUsageResponse.model_validate(
        {
            **totals,
            "period": period,
            "group_by": group_by,
            "since": since,
            "breakdown": [UsageBreakdown.model_validate(row) for row in rows],
            "breakdown_total": total or 0,
        }
    )
