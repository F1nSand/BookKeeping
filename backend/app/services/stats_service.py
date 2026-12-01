from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.schemas.expense import ExpenseTag
from app.schemas.statistics import (
    CategoryAmount, DailyAmount, StatisticsOverview, StatisticsRange, StatisticsSummary, TagDetail,
)
from app.schemas.user import UserProfile
from app.services.expense_queries import ExpenseFilter, list_expenses

AGGREGATES = """
    , totals AS (
        SELECT COALESCE(SUM(amount_cents), 0) AS raw_total,
               COALESCE(SUM(amount_cents) FILTER (WHERE excluded), 0) AS excluded_total,
               COUNT(*) FILTER (WHERE NOT excluded) AS net_count
        FROM matched
    ), days AS (
        SELECT expense_date AS date, SUM(amount_cents) AS amount_cents, COUNT(*) AS count
        FROM matched WHERE NOT excluded GROUP BY expense_date
    ), categories AS (
        SELECT c.id AS category_id, c.name AS category_name, c.icon,
               SUM(m.amount_cents) AS amount_cents, COUNT(*) AS count
        FROM matched m JOIN categories c ON c.id = m.category_id
        WHERE NOT m.excluded GROUP BY c.id
    ), tag_totals AS (
        SELECT t.id AS tag_id, t.name AS tag_name, m.excluded,
               SUM(m.amount_cents) AS amount_cents, COUNT(*) AS count
        FROM matched m JOIN expense_tags et ON et.expense_id = m.id
        JOIN tags t ON t.id = et.tag_id AND t.user_id = :user_id
        WHERE NOT m.excluded OR t.id = ANY(CAST(:excluded_ids AS bigint[]))
        GROUP BY t.id, m.excluded
    )
    SELECT totals.*,
           COALESCE((SELECT jsonb_agg(days ORDER BY date) FROM days), '[]') AS days,
           COALESCE((SELECT jsonb_agg(categories ORDER BY amount_cents DESC, category_id)
                     FROM categories), '[]') AS categories,
           COALESCE((SELECT jsonb_agg(tag_totals ORDER BY amount_cents DESC, tag_id)
                     FROM tag_totals WHERE NOT excluded), '[]') AS net_tags,
           COALESCE((SELECT jsonb_agg(tag_totals ORDER BY amount_cents DESC, tag_id)
                     FROM tag_totals WHERE excluded), '[]') AS excluded_tags
    FROM totals
"""


async def overview(
    db: AsyncSession, user: UserProfile, start: date, end: date, filters: ExpenseFilter,
) -> StatisticsOverview:
    where, params = replace(filters, exclude_tag_ids=[]).conditions(user.id)
    result = await db.execute(
        text(f"""
            WITH matched AS (
                SELECT e.id, e.amount_cents, e.category_id, e.expense_date,
                       EXISTS (
                           SELECT 1 FROM expense_tags et
                           WHERE et.expense_id = e.id AND et.tag_id = ANY(CAST(:excluded_ids AS bigint[]))
                       ) AS excluded
                FROM expenses e {where}
            )
            {AGGREGATES}
        """),
        {**params, "excluded_ids": filters.exclude_tag_ids},
    )
    row = result.mappings().one()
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
    return StatisticsOverview(
        range=StatisticsRange(start_date=start, end_date=end, days_count=day_count),
        summary=StatisticsSummary(
            raw_total_cents=raw, excluded_total_cents=excluded, net_total_cents=net,
            net_count=row["net_count"], daily_avg_cents=(2 * net + elapsed) // (2 * elapsed) if elapsed else 0,
        ),
        excluded_tags=row["excluded_tags"],
        daily_series=daily,
        category_breakdown=[
            CategoryAmount(**item, ratio=item["amount_cents"] / net if net else 0)
            for item in row["categories"]
        ],
        tag_ranking=row["net_tags"],
    )


async def tag_detail(
    db: AsyncSession, user: UserProfile, tag_id: int, filters: ExpenseFilter, page: int, page_size: int,
) -> TagDetail:
    result = await db.execute(
        text("SELECT id, name FROM tags WHERE id = :tag_id AND user_id = :user_id"),
        {"tag_id": tag_id, "user_id": user.id},
    )
    tag = result.mappings().one_or_none()
    if tag is None:
        raise ApiError(404, 40401, "标签不存在")
    expenses = await list_expenses(db, user, replace(filters, required_tag_id=tag_id), page, page_size)
    return TagDetail(
        tag=ExpenseTag.model_validate(tag), total_cents=expenses.total_cents,
        count=expenses.total_count, items=expenses.items,
    )
