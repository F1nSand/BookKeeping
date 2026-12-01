from datetime import date

from pydantic import BaseModel


class CalendarDay(BaseModel):
    date: date
    total_cents: int
    count: int


class CalendarMonth(BaseModel):
    year: int
    month: int
    month_total_cents: int
    days: list[CalendarDay]
