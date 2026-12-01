from dataclasses import replace
from typing import Any

from sqlalchemy import Select, literal_column, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.expense_filter import ExpenseFilter, tag_match
from app.db.tables import expenses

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
        JOIN tags t ON t.id = et.tag_id AND t.ledger_id = :ledger_id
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


async def overview_rows(db: AsyncSession, ledger_id: int, filters: ExpenseFilter, *, include_members: bool = False):
    candidates = replace(filters, exclude_tag_ids=[])
    matched = select(
        expenses.c.id, expenses.c.amount_cents, expenses.c.category_id, expenses.c.expense_date, expenses.c.created_by_user_id,
        tag_match(filters.exclude_tag_ids).label("excluded"),
    ).where(candidates.conditions(ledger_id)).cte("matched")
    aggregates = AGGREGATES
    if include_members:
        aggregates = aggregates.replace("SELECT totals.*,", """SELECT totals.*,
            COALESCE((SELECT jsonb_agg(member ORDER BY amount_cents DESC, user_id) FROM (
                SELECT u.id AS user_id, u.nickname, sum(m.amount_cents) AS amount_cents, count(*) AS count
                FROM matched m JOIN users u ON u.id = m.created_by_user_id
                WHERE NOT m.excluded GROUP BY u.id
            ) member), '[]') AS members,
        """)
    query: Select[tuple[Any]] = select(literal_column("*")).select_from(text(
        "(WITH " + aggregates.lstrip().removeprefix(",") + ") AS overview"
    )).add_cte(matched).params(ledger_id=ledger_id, excluded_ids=filters.exclude_tag_ids)
    return (await db.execute(query)).mappings().one()


async def historical_tag(db: AsyncSession, ledger_id: int, tag_id: int):
    result = await db.execute(
        text("SELECT id, name FROM tags WHERE id = :tag_id AND ledger_id = :ledger_id"),
        {"tag_id": tag_id, "ledger_id": ledger_id},
    )
    return result.mappings().one_or_none()
