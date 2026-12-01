from dataclasses import dataclass, field
from datetime import date
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.expense import CategorySummary, Expense, ExpensePage, RecentTag, TodayExpenses
from app.schemas.user import UserProfile
from app.services.tag_service import list_tags

EXPENSE_SELECT = """
    SELECT e.id, e.amount_cents, e.expense_date, e.expense_time, e.note,
           e.source, e.client_request_id,
           jsonb_build_object('id', c.id, 'name', c.name, 'icon', c.icon) AS category,
           COALESCE((
               SELECT jsonb_agg(jsonb_build_object('id', t.id, 'name', t.name) ORDER BY t.id)
               FROM expense_tags et JOIN tags t ON t.id = et.tag_id
               WHERE et.expense_id = e.id AND t.user_id = e.user_id
           ), '[]'::jsonb) AS tags
    FROM expenses e JOIN categories c ON c.id = e.category_id
"""
SORT = " ORDER BY e.expense_time DESC, e.id DESC"


@dataclass(frozen=True)
class ExpenseFilter:
    start_date: date | None
    end_date: date | None
    category_ids: list[int] = field(default_factory=list)
    include_tag_ids: list[int] = field(default_factory=list)
    exclude_tag_ids: list[int] = field(default_factory=list)
    required_tag_id: int | None = None

    def conditions(self, user_id: int) -> tuple[str, dict]:
        clauses = ["e.user_id = :user_id", "e.deleted_at IS NULL"]
        params = {"user_id": user_id}
        if self.start_date is not None:
            clauses.append("e.expense_date >= :start_date")
            params["start_date"] = self.start_date
        if self.end_date is not None:
            clauses.append("e.expense_date <= :end_date")
            params["end_date"] = self.end_date
        if self.category_ids:
            clauses.append("e.category_id = ANY(:category_ids)")
            params["category_ids"] = self.category_ids
        if self.include_tag_ids:
            clauses.append("""
                EXISTS (SELECT 1 FROM expense_tags et
                        WHERE et.expense_id = e.id AND et.tag_id = ANY(:include_tag_ids))
            """)
            params["include_tag_ids"] = self.include_tag_ids
        if self.exclude_tag_ids:
            clauses.append("""
                NOT EXISTS (SELECT 1 FROM expense_tags et
                            WHERE et.expense_id = e.id AND et.tag_id = ANY(:exclude_tag_ids))
            """)
            params["exclude_tag_ids"] = self.exclude_tag_ids
        if self.required_tag_id is not None:
            clauses.append("""
                EXISTS (SELECT 1 FROM expense_tags et
                        WHERE et.expense_id = e.id AND et.tag_id = :required_tag_id)
            """)
            params["required_tag_id"] = self.required_tag_id
        return " WHERE " + " AND ".join(clauses), params


def expense_model(row, timezone: str) -> Expense:
    values = dict(row)
    values["expense_time"] = values["expense_time"].astimezone(ZoneInfo(timezone))
    return Expense.model_validate(values)


async def get_expense(db: AsyncSession, user: UserProfile, expense_id: int) -> Expense:
    result = await db.execute(
        text(EXPENSE_SELECT + " WHERE e.user_id = :user_id AND e.id = :expense_id"),
        {"user_id": user.id, "expense_id": expense_id},
    )
    return expense_model(result.mappings().one(), user.timezone)


async def today_expenses(db: AsyncSession, user: UserProfile, day: date) -> TodayExpenses:
    where, params = ExpenseFilter(day, day).conditions(user.id)
    result = await db.execute(text(EXPENSE_SELECT + where + SORT), params)
    items = [expense_model(row, user.timezone) for row in result.mappings()]
    totals: dict[int, int] = {}
    names: dict[int, str] = {}
    for item in items:
        category = item.category
        totals[category.id] = totals.get(category.id, 0) + item.amount_cents
        names[category.id] = category.name
    total = sum(totals.values())
    categories = [
        CategorySummary(
            category_id=category_id, category_name=names[category_id],
            amount_cents=cents, ratio=round(cents / total, 4),
        )
        for category_id, cents in sorted(totals.items(), key=lambda entry: (-entry[1], entry[0]))
    ]
    tags = await list_tags(db, user.id, "recent", None, "", 12)
    return TodayExpenses(
        date=day, total_cents=total, count=len(items), category_summary=categories,
        recent_tags=[RecentTag.model_validate(tag.model_dump()) for tag in tags], items=items,
    )


async def list_expenses(
    db: AsyncSession, user: UserProfile, filters: ExpenseFilter, page: int, page_size: int
) -> ExpensePage:
    where, params = filters.conditions(user.id)
    query = text(f"""
        WITH filtered AS (
            SELECT e.id FROM expenses e {where}
        ), totals AS (
            SELECT COUNT(*) AS total_count, COALESCE(SUM(e.amount_cents), 0) AS total_cents
            FROM filtered f JOIN expenses e ON e.id = f.id
        )
        SELECT totals.*, item.*
        FROM totals LEFT JOIN LATERAL (
            {EXPENSE_SELECT}
            JOIN filtered f ON f.id = e.id
            {SORT} LIMIT :limit OFFSET :offset
        ) item ON TRUE
        ORDER BY item.expense_time DESC, item.id DESC
    """)
    result = await db.execute(query, {**params, "limit": page_size, "offset": (page - 1) * page_size})
    rows = result.mappings().all()
    return ExpensePage(
        total_count=rows[0]["total_count"], total_cents=rows[0]["total_cents"],
        page=page, page_size=page_size,
        items=[expense_model(row, user.timezone) for row in rows if row["id"] is not None],
    )
