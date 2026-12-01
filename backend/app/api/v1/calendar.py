from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import Database, PersonalLedger
from app.schemas.calendar import CalendarMonth
from app.schemas.common import ApiResponse
from app.services import calendar_service

router = APIRouter(prefix="/calendar", tags=["calendar"])


@router.get("/month")
async def monthly_calendar(
    user: PersonalLedger,
    db: Database,
    year: Annotated[int, Query(ge=1, le=9999)],
    month: Annotated[int, Query(ge=1, le=12)],
) -> ApiResponse[CalendarMonth]:
    return ApiResponse(data=await calendar_service.monthly_calendar(db, user.id, year, month))
