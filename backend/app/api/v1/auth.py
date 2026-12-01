from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import ApiError
from app.core.security import decode_user_id, signing_key
from app.db.session import get_db_session
from app.schemas.common import ApiResponse
from app.schemas.user import LoginRequest, LoginResult, UserProfile, UserUpdate
from app.services import auth_service, user_service

router = APIRouter(tags=["auth"])
bearer = HTTPBearer(auto_error=False)
Database = Annotated[AsyncSession, Depends(get_db_session)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def token_user_id(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    settings: AppSettings,
) -> int:
    if credentials is None:
        raise ApiError(401, 40101, "请先登录")
    return decode_user_id(credentials.credentials, signing_key(settings))


TokenUserId = Annotated[int, Depends(token_user_id)]


async def active_user(user_id: TokenUserId, db: Database) -> UserProfile:
    return await user_service.get_profile(db, user_id)


CurrentUser = Annotated[UserProfile, Depends(active_user)]


@router.post("/auth/wx-login")
async def wx_login(body: LoginRequest, settings: AppSettings, db: Database) -> ApiResponse[LoginResult]:
    return ApiResponse(data=await auth_service.login(body.code, settings, db))


@router.get("/users/me")
async def get_me(user: CurrentUser) -> ApiResponse[UserProfile]:
    return ApiResponse(data=user)


@router.patch("/users/me")
async def patch_me(body: UserUpdate, user_id: TokenUserId, db: Database) -> ApiResponse[UserProfile]:
    return ApiResponse(data=await user_service.update_profile(db, user_id, body))
