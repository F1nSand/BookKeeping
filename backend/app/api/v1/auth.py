from fastapi import APIRouter, Depends

from app.api.deps import Actor, AppSettings, CurrentUser, Database, WeChatClient
from app.core.rate_limit import throttle_login
from app.schemas.common import ApiResponse
from app.schemas.user import LoginRequest, LoginResult, UserProfile, UserUpdate
from app.services import auth_service, user_service

router = APIRouter(tags=["auth"])


@router.post("/auth/wx-login", dependencies=[Depends(throttle_login)])
async def wx_login(body: LoginRequest, settings: AppSettings, db: Database, client: WeChatClient) -> ApiResponse[LoginResult]:
    return ApiResponse(data=await auth_service.login(body.code, settings, db, client))


@router.get("/users/me")
async def get_me(user: CurrentUser) -> ApiResponse[UserProfile]:
    return ApiResponse(data=user)


@router.patch("/users/me")
async def patch_me(body: UserUpdate, actor: Actor, db: Database) -> ApiResponse[UserProfile]:
    return ApiResponse(data=await user_service.update_profile(db, actor.user_id, body))
