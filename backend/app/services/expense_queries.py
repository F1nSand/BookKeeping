from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.principal import LedgerContext
from app.repositories.expenses_read import today_items
from app.repositories.tags import list_tags
from app.schemas.expense import CategorySummary, LedgerTodayExpenses, RecentTag


def category_ratio(amount: int, total: int, *, digits: int | None = None) -> float:
    ratio = amount / total if total else 0.0
    return ratio if digits is None else round(ratio, digits)


async def today_expenses(db: AsyncSession, user: LedgerContext, day: date) -> LedgerTodayExpenses:
    items = await today_items(db, user, day)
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
            amount_cents=cents, ratio=category_ratio(cents, total, digits=4),
        )
        for category_id, cents in sorted(totals.items(), key=lambda entry: (-entry[1], entry[0]))
    ]
    tags = await list_tags(db, user.id, "recent", None, "", 12)
    return LedgerTodayExpenses(
        date=day, total_cents=total, count=len(items), category_summary=categories,
        recent_tags=[RecentTag.model_validate(tag.model_dump()) for tag in tags], items=items,
    )
