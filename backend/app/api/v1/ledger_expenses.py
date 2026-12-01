from datetime import date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query

from app.api.deps import Actor, Database, LedgerId, SelectedLedger
from app.api.query_params import IdQuery, parse_ids
from app.core.exceptions import ApiError
from app.db.expense_filter import ExpenseFilter
from app.repositories import expenses_read
from app.schemas.catalog import ResourceId
from app.schemas.common import ApiResponse
from app.schemas.expense import (
    BatchRequest,
    BatchResponse,
    ExpenseCreate,
    ExpenseDeletion,
    LedgerExpensePage,
    LedgerExpenseUpdate,
    LedgerTodayExpenses,
    SharedExpense,
)
from app.services import expense_queries, expense_service

router = APIRouter(prefix="/expenses", tags=["expenses"])



@router.get("/today")
async def today(user: SelectedLedger, db: Database, filter_date: Annotated[date | None, Query(alias="date")] = None) -> ApiResponse[LedgerTodayExpenses]:
    day = filter_date or datetime.now(ZoneInfo(user.timezone)).date()
    return ApiResponse(data=await expense_queries.today_expenses(db, user, day))


@router.get("")
async def list_expenses(
    user: SelectedLedger,
    db: Database,
    start_date: date | None = None,
    end_date: date | None = None,
    category_ids: IdQuery = "",
    include_tag_ids: IdQuery = "",
    exclude_tag_ids: IdQuery = "",
    created_by_user_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    include_mode: Literal["or"] = "or",
    page: Annotated[int, Query(ge=1, le=2**31 - 1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ApiResponse[LedgerExpensePage]:
    if start_date and end_date and start_date > end_date:
        raise ApiError(400, 40001, "开始日期不能晚于结束日期")
    filters = ExpenseFilter(
        start_date, end_date, parse_ids(category_ids),
        parse_ids(include_tag_ids), parse_ids(exclude_tag_ids), created_by_user_id=created_by_user_id,
    )
    return ApiResponse(data=await expenses_read.list_expenses(db, user, filters, page, page_size))


@router.post("")
async def create(body: ExpenseCreate, actor: Actor, db: Database, ledger_id: LedgerId) -> ApiResponse[SharedExpense]:
    return ApiResponse(data=await expense_service.create_expense(db, actor, ledger_id, body))


@router.post("/batch-sync", response_model_exclude_none=True)
async def batch_sync(body: BatchRequest, actor: Actor, db: Database, ledger_id: LedgerId) -> ApiResponse[BatchResponse]:
    return ApiResponse(data=BatchResponse(results=await expense_service.batch_sync(db, actor, ledger_id, body)))


@router.patch("/{expense_id}")
async def update(expense_id: ResourceId, body: LedgerExpenseUpdate, actor: Actor, db: Database, ledger_id: LedgerId) -> ApiResponse[SharedExpense]:
    return ApiResponse(data=await expense_service.update_expense(db, actor, ledger_id, expense_id, body, expected_version=body.expected_version))


@router.delete("/{expense_id}")
async def delete(expense_id: ResourceId, actor: Actor, db: Database, ledger_id: LedgerId) -> ApiResponse[ExpenseDeletion]:
    await expense_service.delete_expense(db, actor, ledger_id, expense_id)
    return ApiResponse(data=ExpenseDeletion(expense_id=expense_id))


@router.post("/{expense_id}/restore")
async def restore(expense_id: ResourceId, actor: Actor, db: Database, ledger_id: LedgerId) -> ApiResponse[SharedExpense]:
    return ApiResponse(data=await expense_service.restore_expense(db, actor, ledger_id, expense_id))
