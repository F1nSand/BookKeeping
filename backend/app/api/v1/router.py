from fastapi import APIRouter
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import Database
from app.api.v1 import (
    api_tokens,
    auth,
    calendar,
    catalog,
    expenses,
    ledgers,
    statistics,
)
from app.core.exceptions import ApiError
from app.schemas.common import ApiResponse

router = APIRouter(prefix="/api/v1")
router.include_router(auth.router)
router.include_router(api_tokens.router)
router.include_router(catalog.router)
router.include_router(expenses.router)
router.include_router(calendar.router)
router.include_router(statistics.router)
router.include_router(ledgers.router)
router.include_router(ledgers.invites)


@router.get("/health", tags=["health"])
async def health() -> ApiResponse[dict[str, str]]:
    return ApiResponse(data={"status": "ok"})


@router.get("/health/ready", tags=["health"])
async def readiness(db: Database) -> ApiResponse[dict[str, str]]:
    try:
        await db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        raise ApiError(503, 50000, "数据库尚未就绪") from None
    return ApiResponse(data={"status": "ok"})
