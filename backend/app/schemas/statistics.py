from datetime import date

from pydantic import BaseModel

from app.schemas.expense import Expense, ExpenseTag, SharedExpense


class StatisticsRange(BaseModel):
    start_date: date
    end_date: date
    days_count: int


class StatisticsSummary(BaseModel):
    raw_total_cents: int
    excluded_total_cents: int
    net_total_cents: int
    net_count: int
    daily_avg_cents: int


class DailyAmount(BaseModel):
    date: date
    amount_cents: int
    count: int


class CategoryAmount(BaseModel):
    category_id: int
    category_name: str
    icon: str
    amount_cents: int
    count: int
    ratio: float


class TagAmount(BaseModel):
    tag_id: int
    tag_name: str
    amount_cents: int
    count: int


class StatisticsOverview(BaseModel):
    range: StatisticsRange
    summary: StatisticsSummary
    excluded_tags: list[TagAmount]
    daily_series: list[DailyAmount]
    category_breakdown: list[CategoryAmount]
    tag_ranking: list[TagAmount]


class MemberTotal(BaseModel):
    user_id: int
    nickname: str
    amount_cents: int
    count: int
    ratio: float


class SharedStatisticsOverview(StatisticsOverview):
    member_breakdown: list[MemberTotal]


class TagDetail(BaseModel):
    tag: ExpenseTag
    total_cents: int
    count: int
    items: list[Expense]


class LedgerTagDetail(TagDetail):
    items: list[SharedExpense]  # type: ignore[assignment]
