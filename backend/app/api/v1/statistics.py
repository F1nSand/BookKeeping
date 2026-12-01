from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.v1.auth import CurrentUser, Database
from app.api.v1.expenses import IdQuery, parse_ids
from app.core.exceptions import ApiError
from app.schemas.catalog import ResourceId
from app.schemas.common import ApiResponse
from app.schemas.statistics import StatisticsOverview, TagDetail
from app.services import stats_service
from app.services.expense_queries import ExpenseFilter

router = APIRouter(prefix="/statistics", tags=["statistics"])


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


@router.get("/overview")
async def overview(user: CurrentUser, db: Database, filters: Filters) -> ApiResponse[StatisticsOverview]:
    return ApiResponse(data=await stats_service.overview(db, user, filters.start_date, filters.end_date, filters))


@router.get("/tags/{tag_id}")
async def tag_detail(
    tag_id: ResourceId,
    user: CurrentUser,
    db: Database,
    filters: Filters,
    page: Annotated[int, Query(ge=1, le=2**31 - 1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ApiResponse[TagDetail]:
    return ApiResponse(data=await stats_service.tag_detail(db, user, tag_id, filters, page, page_size))
