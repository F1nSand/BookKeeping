import json
from dataclasses import replace
from typing import Any

from sqlalchemy import Select, bindparam, literal_column, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.expense_filter import ExpenseFilter, tag_match
from app.db.tables import expenses

AGGREGATES = """
    SELECT COALESCE(SUM(amount_cents), 0) AS raw_total,
           COALESCE(SUM(CASE WHEN excluded THEN amount_cents ELSE 0 END), 0) AS excluded_total,
           COUNT(CASE WHEN NOT excluded THEN 1 END) AS net_count,
           (SELECT JSON_ARRAYAGG(JSON_OBJECT('date', date, 'amount_cents', amount_cents, 'count', n))
            FROM (
                SELECT expense_date AS date, SUM(amount_cents) AS amount_cents, COUNT(*) AS n
                FROM matched WHERE NOT excluded GROUP BY expense_date
            ) day_totals) AS days,
           (SELECT JSON_ARRAYAGG(JSON_OBJECT('category_id', category_id, 'category_name', name,
                                            'icon', icon, 'amount_cents', amount_cents, 'count', n))
            FROM (
                SELECT c.id AS category_id, c.name, c.icon, SUM(m.amount_cents) AS amount_cents, COUNT(*) AS n
                FROM matched m JOIN categories c ON c.id = m.category_id
                WHERE NOT m.excluded GROUP BY c.id, c.name, c.icon
            ) category_totals) AS categories,
           (SELECT JSON_ARRAYAGG(JSON_OBJECT('tag_id', tag_id, 'tag_name', name, 'excluded', excluded,
                                            'amount_cents', amount_cents, 'count', n))
            FROM (
                SELECT t.id AS tag_id, t.name, m.excluded, SUM(m.amount_cents) AS amount_cents, COUNT(*) AS n
                FROM matched m JOIN expense_tags et ON et.expense_id = m.id AND et.ledger_id = :ledger_id
                JOIN tags t ON t.id = et.tag_id AND t.ledger_id = et.ledger_id
                WHERE NOT m.excluded OR t.id IN :excluded_ids
                GROUP BY t.id, t.name, m.excluded
            ) tag_totals) AS tags
    FROM matched
"""

MEMBER_AGGREGATE = """
    (SELECT JSON_ARRAYAGG(JSON_OBJECT('user_id', user_id, 'nickname', nickname,
                                     'amount_cents', amount_cents, 'count', n))
     FROM (
         SELECT u.id AS user_id, u.nickname, SUM(m.amount_cents) AS amount_cents, COUNT(*) AS n
         FROM matched m JOIN users u ON u.id = m.created_by_user_id
         WHERE NOT m.excluded GROUP BY u.id, u.nickname
     ) member_totals) AS members,
"""


async def overview_rows(
    db: AsyncSession, ledger_id: int, filters: ExpenseFilter, *, include_members: bool = False,
) -> dict[str, Any]:
    candidates = replace(filters, exclude_tag_ids=[])
    matched = select(
        expenses.c.id, expenses.c.amount_cents, expenses.c.category_id, expenses.c.expense_date,
        expenses.c.created_by_user_id, tag_match(filters.exclude_tag_ids).label("excluded"),
    ).where(candidates.conditions(ledger_id)).cte("matched")
    query = AGGREGATES
    if include_members:
        query = query.replace("SELECT COALESCE", "SELECT " + MEMBER_AGGREGATE + " COALESCE", 1)
    aggregates = text("(" + query + ") AS overview").bindparams(bindparam("excluded_ids", expanding=True))
    statement: Select[tuple[Any]] = select(literal_column("*")).select_from(aggregates).add_cte(matched)
    values = dict((await db.execute(statement, {"ledger_id": ledger_id, "excluded_ids": filters.exclude_tag_ids})).mappings().one())

    for key, id_field in (("categories", "category_id"), ("tags", "tag_id"), ("members", "user_id")):
        values[key] = sorted(json.loads(values.get(key) or "[]"), key=lambda item: (-item["amount_cents"], item[id_field]))
    values["days"] = json.loads(values["days"] or "[]")
    tags = values.pop("tags")
    values["net_tags"] = [tag for tag in tags if not tag["excluded"]]
    values["excluded_tags"] = [tag for tag in tags if tag["excluded"]]
    return values


async def historical_tag(db: AsyncSession, ledger_id: int, tag_id: int):
    result = await db.execute(
        text("SELECT id, name FROM tags WHERE id = :tag_id AND ledger_id = :ledger_id"),
        {"tag_id": tag_id, "ledger_id": ledger_id},
    )
    return result.mappings().one_or_none()
