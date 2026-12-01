from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Select, func, literal_column, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.core.principal import LedgerContext
from app.db.expense_filter import ExpenseFilter
from app.db.tables import expenses
from app.schemas.calendar import CalendarDay
from app.schemas.expense import LedgerExpensePage, SharedExpense

EXPENSE_SELECT = """
    SELECT e.id, e.amount_cents, e.expense_date, e.expense_time, e.note,
           e.source, e.client_request_id, e.version,
           jsonb_build_object('user_id', creator.id, 'nickname', creator.nickname) AS created_by,
           jsonb_build_object('id', c.id, 'name', c.name, 'icon', c.icon) AS category,
           COALESCE((
               SELECT jsonb_agg(jsonb_build_object('id', t.id, 'name', t.name) ORDER BY t.id)
               FROM expense_tags et JOIN tags t ON t.id = et.tag_id
               WHERE et.expense_id = e.id AND t.ledger_id = e.ledger_id
           ), '[]'::jsonb) AS tags
    FROM expenses e JOIN categories c ON c.id = e.category_id
    JOIN users creator ON creator.id = e.created_by_user_id
"""
SORT = " ORDER BY e.expense_time DESC, e.id DESC"


async def get_expense(db: AsyncSession, user: LedgerContext, expense_id: int) -> SharedExpense:
    result = await db.execute(
        text(EXPENSE_SELECT + " WHERE e.ledger_id = :ledger_id AND e.id = :expense_id"),
        {"ledger_id": user.id, "expense_id": expense_id},
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise ApiError(404, 40401, "账单不存在")
    return expense_model(row, user.timezone)


def expense_model(row, timezone: str) -> SharedExpense:
    values = dict(row)
    values["expense_time"] = values["expense_time"].astimezone(ZoneInfo(timezone))
    return SharedExpense.model_validate(values)


async def today_items(db: AsyncSession, user: LedgerContext, day: date) -> list[SharedExpense]:
    result = await db.execute(text(
        EXPENSE_SELECT + " WHERE e.ledger_id = :ledger_id AND e.deleted_at IS NULL AND e.expense_date = :day" + SORT,
    ), {"ledger_id": user.id, "day": day})
    return [expense_model(row, user.timezone) for row in result.mappings()]


async def list_expenses(
    db: AsyncSession, user: LedgerContext, filters: ExpenseFilter, page: int, page_size: int,
) -> LedgerExpensePage:
    filtered = select(
        expenses.c.id, expenses.c.ledger_id, expenses.c.amount_cents, expenses.c.category_id,
        expenses.c.expense_date, expenses.c.expense_time, expenses.c.note,
        expenses.c.source, expenses.c.client_request_id, expenses.c.version, expenses.c.created_by_user_id,
    ).where(filters.conditions(user.id)).cte("filtered")
    projection = EXPENSE_SELECT.replace("FROM expenses e", "FROM page_rows e")
    statement: Select[tuple[Any]] = select(literal_column("*")).select_from(text(f"""(
        WITH totals AS (
            SELECT COUNT(*) AS total_count, COALESCE(SUM(amount_cents), 0) AS total_cents FROM filtered
        ), page_rows AS (
            SELECT * FROM filtered ORDER BY expense_time DESC, id DESC LIMIT :limit OFFSET :offset
        )
        SELECT totals.*, item.*
        FROM totals LEFT JOIN LATERAL ({projection}) item ON TRUE
        ORDER BY item.expense_time DESC, item.id DESC
    ) AS page_result""")).order_by(text("expense_time DESC, id DESC")).add_cte(filtered).params(limit=page_size, offset=(page - 1) * page_size)
    rows = (await db.execute(statement)).mappings().all()
    return LedgerExpensePage(
        total_count=rows[0]["total_count"], total_cents=rows[0]["total_cents"],
        page=page, page_size=page_size,
        items=[expense_model(row, user.timezone) for row in rows if row["id"] is not None],
    )


async def calendar_days(db: AsyncSession, ledger_id: int, start: date, end: date) -> list[CalendarDay]:
    day = expenses.c.expense_date
    rows = await db.execute(select(
        day.label("date"), func.sum(expenses.c.amount_cents).label("total_cents"), func.count().label("count"),
    ).where(ExpenseFilter(start, end).conditions(ledger_id)).group_by(day).order_by(day))
    return [CalendarDay.model_validate(row) for row in rows.mappings()]
