from fastapi import APIRouter

from app.api.v1 import auth, calendar, catalog, expenses, statistics
from app.schemas.common import ApiResponse

router = APIRouter(prefix="/api/v1")
router.include_router(auth.router)
router.include_router(catalog.router)
router.include_router(expenses.router)
router.include_router(calendar.router)
router.include_router(statistics.router)


@router.get("/health", tags=["health"])
async def health() -> ApiResponse[dict[str, str]]:
    return ApiResponse(data={"status": "ok"})
