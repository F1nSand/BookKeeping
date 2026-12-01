from typing import Annotated, Literal

from fastapi import APIRouter, Query

from app.api.deps import Actor, Database, LedgerId, SelectedLedger
from app.repositories import categories
from app.repositories import tags as tag_repository
from app.schemas.catalog import (
    Category,
    CategoryCreate,
    CategoryDeletion,
    CategoryUpdate,
    Items,
    ResourceId,
    Tag,
    TagCreate,
    TagCreation,
    TagDeletion,
    TagUpdate,
)
from app.schemas.common import ApiResponse
from app.services import category_service, tag_service

router = APIRouter()


@router.get("/categories", tags=["categories"])
async def list_categories(user: SelectedLedger, db: Database) -> ApiResponse[Items[Category]]:
    items = await categories.list_categories(db, user.id)
    return ApiResponse(data=Items(items=items))


@router.post("/categories", tags=["categories"], status_code=201)
async def create_category(
    body: CategoryCreate, actor: Actor, db: Database, ledger_id: LedgerId
) -> ApiResponse[Category]:
    return ApiResponse(data=await category_service.create_category(db, actor, ledger_id, body))


@router.patch("/categories/{category_id}", tags=["categories"])
async def update_category(
    category_id: ResourceId, body: CategoryUpdate, actor: Actor, db: Database, ledger_id: LedgerId
) -> ApiResponse[Category]:
    return ApiResponse(data=await category_service.update_category(db, actor, ledger_id, category_id, body))


@router.delete("/categories/{category_id}", tags=["categories"])
async def delete_category(
    category_id: ResourceId, actor: Actor, db: Database, ledger_id: LedgerId, reassign_to_fallback: bool = False
) -> ApiResponse[CategoryDeletion]:
    await category_service.delete_category(db, actor, ledger_id, category_id, reassign_to_fallback)
    return ApiResponse(data=CategoryDeletion(category_id=category_id))


@router.get("/tags", tags=["tags"])
async def list_tags(
    user: SelectedLedger,
    db: Database,
    sort: Literal["recent", "frequent"] = "recent",
    category_id: ResourceId | None = None,
    keyword: Annotated[str, Query(max_length=120)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ApiResponse[Items[Tag]]:
    items = await tag_repository.list_tags(db, user.id, sort, category_id, keyword, limit)
    return ApiResponse(data=Items(items=items))


@router.post("/tags", tags=["tags"])
async def create_tag(body: TagCreate, actor: Actor, db: Database, ledger_id: LedgerId) -> ApiResponse[TagCreation]:
    return ApiResponse(data=await tag_service.create_tag(db, actor, ledger_id, body))


@router.patch("/tags/{tag_id}", tags=["tags"])
async def update_tag(
    tag_id: ResourceId, body: TagUpdate, actor: Actor, db: Database, ledger_id: LedgerId
) -> ApiResponse[Tag]:
    return ApiResponse(data=await tag_service.update_tag(db, actor, ledger_id, tag_id, body))


@router.delete("/tags/{tag_id}", tags=["tags"])
async def delete_tag(
    tag_id: ResourceId, actor: Actor, db: Database, ledger_id: LedgerId, remove_from_history: bool = False
) -> ApiResponse[TagDeletion]:
    await tag_service.delete_tag(db, actor, ledger_id, tag_id, remove_from_history)
    return ApiResponse(data=TagDeletion(tag_id=tag_id))
