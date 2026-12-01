from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import Database, PersonalLedger
from app.api.query_params import Filters
from app.schemas.catalog import ResourceId
from app.schemas.common import ApiResponse
from app.schemas.statistics import StatisticsOverview, TagDetail
from app.services import stats_service

router = APIRouter(prefix="/statistics", tags=["statistics"])


@router.get("/overview")
async def overview(user: PersonalLedger, db: Database, filters: Filters) -> ApiResponse[StatisticsOverview]:
    return ApiResponse(data=await stats_service.overview(db, user, filters))


@router.get("/tags/{tag_id}")
async def tag_detail(
    tag_id: ResourceId,
    user: PersonalLedger,
    db: Database,
    filters: Filters,
    page: Annotated[int, Query(ge=1, le=2**31 - 1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ApiResponse[TagDetail]:
    return ApiResponse(data=await stats_service.tag_detail(db, user, tag_id, filters, page, page_size))
