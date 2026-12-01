from calendar import monthrange
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.expenses_read import calendar_days
from app.schemas.calendar import CalendarMonth


async def monthly_calendar(db: AsyncSession, ledger_id: int, year: int, month: int) -> CalendarMonth:
    days = await calendar_days(db, ledger_id, date(year, month, 1), date(year, month, monthrange(year, month)[1]))
    return CalendarMonth(year=year, month=month, month_total_cents=sum(day.total_cents for day in days), days=days)
