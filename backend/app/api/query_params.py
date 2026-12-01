from datetime import date
from typing import Annotated

from fastapi import Depends, Query

from app.core.exceptions import ApiError
from app.db.expense_filter import ExpenseFilter

IdQuery = Annotated[str, Query(max_length=2000)]


def parse_ids(value: str) -> list[int]:
    if not value.strip():
        return []
    parts = [part.strip() for part in value.split(",")]
    try:
        ids = [int(part) for part in parts if part.isascii() and part.isdecimal()]
    except ValueError as error:
        raise ApiError(400, 40001, "筛选 ID 无效") from error
    if len(ids) != len(parts) or any(not 0 < item <= 2**63 - 1 for item in ids):
        raise ApiError(400, 40001, "筛选 ID 无效")
    return sorted(set(ids))


def statistics_filter(
    start_date: date,
    end_date: date,
    category_ids: IdQuery = "",
    include_tag_ids: IdQuery = "",
    exclude_tag_ids: IdQuery = "",
) -> ExpenseFilter:
    if not 0 <= (end_date - start_date).days < 366:
        raise ApiError(400, 40001, "统计日期范围须为 1 至 366 天")
    return ExpenseFilter(
        start_date, end_date, parse_ids(category_ids),
        parse_ids(include_tag_ids), parse_ids(exclude_tag_ids),
    )


Filters = Annotated[ExpenseFilter, Depends(statistics_filter)]
