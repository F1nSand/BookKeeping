from fastapi import APIRouter, Response, status

from app.api.deps import Actor, AppSettings, Database
from app.schemas.api_token import (
    ApiTokenCreate,
    ApiTokenCreated,
    ApiTokenItem,
    ApiTokenList,
    ApiTokenRevocation,
    ApiTokenUpdate,
)
from app.schemas.catalog import ResourceId
from app.schemas.common import ApiResponse
from app.services import api_token_service

router = APIRouter(prefix="/api-tokens", tags=["api-tokens"])


@router.get("")
async def list_api_tokens(
    actor: Actor, db: Database, settings: AppSettings, response: Response,
) -> ApiResponse[ApiTokenList]:
    response.headers["Cache-Control"] = "no-store"
    return ApiResponse(data=await api_token_service.list_tokens(
        db, actor, mcp_endpoint=settings.mcp_public_url.strip(),
    ))


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_api_token(
    body: ApiTokenCreate, actor: Actor, db: Database, settings: AppSettings, response: Response,
) -> ApiResponse[ApiTokenCreated]:
    response.headers["Cache-Control"] = "no-store"
    return ApiResponse(data=await api_token_service.create_token(
        db, actor, body, mcp_endpoint=settings.mcp_public_url.strip(),
    ))


@router.patch("/{token_id}")
async def update_api_token(
    token_id: ResourceId, body: ApiTokenUpdate, actor: Actor, db: Database, response: Response,
) -> ApiResponse[ApiTokenItem]:
    response.headers["Cache-Control"] = "no-store"
    return ApiResponse(data=await api_token_service.update_token(db, actor, token_id, body))


@router.delete("/{token_id}")
async def revoke_api_token(
    token_id: ResourceId, actor: Actor, db: Database,
) -> ApiResponse[ApiTokenRevocation]:
    await api_token_service.revoke_token(db, actor, token_id)
    return ApiResponse(data=ApiTokenRevocation(id=token_id))
