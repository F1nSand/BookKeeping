from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.core.principal import LedgerContext
from app.db.expense_filter import ExpenseFilter
from app.repositories.expenses_read import list_expenses
from app.repositories.statistics import historical_tag, overview_rows
from app.schemas.expense import ExpenseTag
from app.schemas.statistics import (
    CategoryAmount,
    DailyAmount,
    LedgerTagDetail,
    MemberTotal,
    SharedStatisticsOverview,
    StatisticsRange,
    StatisticsSummary,
)
from app.services.expense_queries import category_ratio


async def overview(
    db: AsyncSession, user: LedgerContext, filters: ExpenseFilter,
) -> SharedStatisticsOverview:
    start, end = filters.start_date, filters.end_date
    assert start is not None and end is not None
    row = await overview_rows(db, user.id, filters, include_members=user.shared)
    day_count = (end - start).days + 1
    today = datetime.now(ZoneInfo(user.timezone)).date()
    elapsed = max(0, (min(end, today) - start).days + 1)
    raw = int(row["raw_total"])
    excluded = int(row["excluded_total"])
    net = raw - excluded
    grouped_days = {item["date"]: item for item in row["days"]}
    daily = []
    for offset in range(day_count):
        day = start + timedelta(days=offset)
        amounts = grouped_days.get(day.isoformat())
        daily.append(DailyAmount.model_validate(amounts) if amounts else DailyAmount(
            date=day, amount_cents=0, count=0,
        ))
    return SharedStatisticsOverview(
        range=StatisticsRange(start_date=start, end_date=end, days_count=day_count),
        summary=StatisticsSummary(
            raw_total_cents=raw, excluded_total_cents=excluded, net_total_cents=net,
            net_count=row["net_count"], daily_avg_cents=(2 * net + elapsed) // (2 * elapsed) if elapsed else 0,
        ),
        excluded_tags=row["excluded_tags"],
        daily_series=daily,
        category_breakdown=[
            CategoryAmount(**item, ratio=category_ratio(item["amount_cents"], net))
            for item in row["categories"]
        ],
        tag_ranking=row["net_tags"],
        member_breakdown=[
            MemberTotal(**item, ratio=category_ratio(item["amount_cents"], net))
            for item in row.get("members", [])
        ],
    )


async def tag_detail(
    db: AsyncSession, user: LedgerContext, tag_id: int, filters: ExpenseFilter, page: int, page_size: int,
) -> LedgerTagDetail:
    tag = await historical_tag(db, user.id, tag_id)
    if tag is None:
        raise ApiError(404, 40401, "标签不存在")
    expenses = await list_expenses(db, user, replace(filters, required_tag_id=tag_id), page, page_size)
    return LedgerTagDetail(
        tag=ExpenseTag.model_validate(tag), total_cents=expenses.total_cents,
        count=expenses.total_count, items=expenses.items,
    )
