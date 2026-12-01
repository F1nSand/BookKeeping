from datetime import date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query

from app.api.v1.auth import CurrentUser, Database
from app.core.exceptions import ApiError
from app.schemas.catalog import ResourceId
from app.schemas.common import ApiResponse
from app.schemas.expense import (
    BatchRequest, BatchResponse, Expense, ExpenseCreate, ExpenseDeletion,
    ExpensePage, ExpenseUpdate, TodayExpenses,
)
from app.services import expense_queries, expense_service

router = APIRouter(prefix="/expenses", tags=["expenses"])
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


@router.get("/today")
async def today(user: CurrentUser, db: Database, filter_date: Annotated[date | None, Query(alias="date")] = None) -> ApiResponse[TodayExpenses]:
    day = filter_date or datetime.now(ZoneInfo(user.timezone)).date()
    return ApiResponse(data=await expense_queries.today_expenses(db, user, day))


@router.get("")
async def list_expenses(
    user: CurrentUser,
    db: Database,
    start_date: date | None = None,
    end_date: date | None = None,
    category_ids: IdQuery = "",
    include_tag_ids: IdQuery = "",
    exclude_tag_ids: IdQuery = "",
    include_mode: Literal["or"] = "or",
    page: Annotated[int, Query(ge=1, le=2**31 - 1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ApiResponse[ExpensePage]:
    if start_date and end_date and start_date > end_date:
        raise ApiError(400, 40001, "开始日期不能晚于结束日期")
    filters = expense_queries.ExpenseFilter(
        start_date, end_date, parse_ids(category_ids),
        parse_ids(include_tag_ids), parse_ids(exclude_tag_ids),
    )
    return ApiResponse(data=await expense_queries.list_expenses(db, user, filters, page, page_size))


@router.post("")
async def create(body: ExpenseCreate, user: CurrentUser, db: Database) -> ApiResponse[Expense]:
    return ApiResponse(data=await expense_service.create_expense(db, user, body))


@router.post("/batch-sync", response_model_exclude_none=True)
async def batch_sync(body: BatchRequest, user: CurrentUser, db: Database) -> ApiResponse[BatchResponse]:
    return ApiResponse(data=BatchResponse(results=await expense_service.batch_sync(db, user, body)))


@router.patch("/{expense_id}")
async def update(expense_id: ResourceId, body: ExpenseUpdate, user: CurrentUser, db: Database) -> ApiResponse[Expense]:
    return ApiResponse(data=await expense_service.update_expense(db, user, expense_id, body))


@router.delete("/{expense_id}")
async def delete(expense_id: ResourceId, user: CurrentUser, db: Database) -> ApiResponse[ExpenseDeletion]:
    await expense_service.delete_expense(db, user.id, expense_id)
    return ApiResponse(data=ExpenseDeletion(expense_id=expense_id))


@router.post("/{expense_id}/restore")
async def restore(expense_id: ResourceId, user: CurrentUser, db: Database) -> ApiResponse[Expense]:
    return ApiResponse(data=await expense_service.restore_expense(db, user, expense_id))
