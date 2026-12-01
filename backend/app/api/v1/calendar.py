from calendar import monthrange
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import text

from app.api.v1.auth import CurrentUser, Database
from app.schemas.common import ApiResponse
from app.services.expense_queries import ExpenseFilter

router = APIRouter(prefix="/calendar", tags=["calendar"])


class CalendarDay(BaseModel):
    date: date
    total_cents: int
    count: int


class CalendarMonth(BaseModel):
    year: int
    month: int
    month_total_cents: int
    days: list[CalendarDay]


@router.get("/month")
async def monthly_calendar(
    user: CurrentUser,
    db: Database,
    year: Annotated[int, Query(ge=1, le=9999)],
    month: Annotated[int, Query(ge=1, le=12)],
) -> ApiResponse[CalendarMonth]:
    first = date(year, month, 1)
    last = date(year, month, monthrange(year, month)[1])
    where, params = ExpenseFilter(first, last).conditions(user.id)
    rows = await db.execute(
        text(f"""
            SELECT e.expense_date AS date, SUM(e.amount_cents) AS total_cents, COUNT(*) AS count
            FROM expenses e {where}
            GROUP BY e.expense_date ORDER BY e.expense_date
        """),
        params,
    )
    days = [CalendarDay.model_validate(row) for row in rows.mappings()]
    return ApiResponse(data=CalendarMonth(
        year=year, month=month, month_total_cents=sum(day.total_cents for day in days), days=days,
    ))
