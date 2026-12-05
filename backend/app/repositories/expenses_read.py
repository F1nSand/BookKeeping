from collections.abc import Sequence
from datetime import date
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, func, literal_column, select, text
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.core.principal import LedgerContext
from app.db.expense_filter import ExpenseFilter
from app.db.mysql import utc_datetime
from app.db.tables import expenses
from app.schemas.calendar import CalendarDay
from app.schemas.expense import LedgerExpensePage, SharedExpense

EXPENSE_SELECT = """
    SELECT e.id, e.amount_cents, e.expense_date, e.expense_time, e.note,
           e.source, e.client_request_id, e.version,
           creator.id AS creator_id, creator.nickname,
           c.id AS category_id, c.name AS category_name, c.icon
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
    return (await expense_models(db, user, [row]))[0]


async def expense_models(
    db: AsyncSession, user: LedgerContext, rows: Sequence[RowMapping],
) -> list[SharedExpense]:
    if not rows:
        return []
    ids = [row["id"] for row in rows]
    tag_rows = await db.execute(text("""
        SELECT et.expense_id, t.id, t.name
        FROM expense_tags et JOIN tags t ON t.ledger_id = et.ledger_id AND t.id = et.tag_id
        WHERE et.ledger_id = :ledger_id AND et.expense_id IN :ids
        ORDER BY t.id
    """).bindparams(bindparam("ids", expanding=True)), {"ledger_id": user.id, "ids": ids})
    tags: dict[int, list[dict[str, str | int]]] = {}
    for tag in tag_rows:
        tags.setdefault(tag.expense_id, []).append({"id": tag.id, "name": tag.name})
    timezone = ZoneInfo(user.timezone)
    return [SharedExpense.model_validate({
        **row,
        "expense_time": utc_datetime(row["expense_time"]).astimezone(timezone),
        "created_by": {"user_id": row["creator_id"], "nickname": row["nickname"]},
        "category": {"id": row["category_id"], "name": row["category_name"], "icon": row["icon"]},
        "tags": tags.get(row["id"], []),
    }) for row in rows]


async def today_items(db: AsyncSession, user: LedgerContext, day: date) -> list[SharedExpense]:
    result = await db.execute(text(
        EXPENSE_SELECT + " WHERE e.ledger_id = :ledger_id AND e.deleted_at IS NULL AND e.expense_date = :day" + SORT,
    ), {"ledger_id": user.id, "day": day})
    return await expense_models(db, user, result.mappings().all())


async def list_expenses(
    db: AsyncSession, user: LedgerContext, filters: ExpenseFilter, page: int, page_size: int,
) -> LedgerExpensePage:
    conditions = filters.conditions(user.id)
    totals = (await db.execute(select(
        func.count().label("total_count"),
        func.coalesce(func.sum(expenses.c.amount_cents), 0).label("total_cents"),
    ).where(conditions))).one()
    expense_ids = select(expenses.c.id).where(conditions).order_by(
        expenses.c.expense_time.desc(), expenses.c.id.desc(),
    ).limit(page_size).offset((page - 1) * page_size).cte("page_ids")
    rows = (await db.execute(select(literal_column("*")).select_from(text(
        "(" + EXPENSE_SELECT + " JOIN page_ids ON page_ids.id = e.id) AS page_items"
    )).add_cte(expense_ids).order_by(text("expense_time DESC, id DESC")))).mappings().all()
    return LedgerExpensePage(
        total_count=totals.total_count, total_cents=totals.total_cents,
        page=page, page_size=page_size, items=await expense_models(db, user, rows),
    )


async def calendar_days(db: AsyncSession, ledger_id: int, start: date, end: date) -> list[CalendarDay]:
    day = expenses.c.expense_date
    rows = await db.execute(select(
        day.label("date"), func.sum(expenses.c.amount_cents).label("total_cents"), func.count().label("count"),
    ).where(ExpenseFilter(start, end).conditions(ledger_id)).group_by(day).order_by(day))
    return [CalendarDay.model_validate(row) for row in rows.mappings()]
