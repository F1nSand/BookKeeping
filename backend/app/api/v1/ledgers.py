from typing import Annotated

from fastapi import APIRouter, Path, Response

from app.api.deps import Actor, Database, LedgerId
from app.api.v1 import (
    ledger_calendar,
    ledger_catalog,
    ledger_expenses,
    ledger_statistics,
)
from app.schemas.catalog import Items, ResourceId
from app.schemas.common import ApiResponse
from app.schemas.ledger import (
    InviteCreate,
    LedgerCreate,
    LedgerDeparture,
    LedgerDetail,
    LedgerInvite,
    LedgerInvitePreview,
    LedgerMember,
    LedgerSummary,
    LedgerUpdate,
    MemberRemoval,
    MemberUpdate,
)
from app.services import ledger_service

router = APIRouter(prefix="/ledgers", tags=["ledgers"])
invites = APIRouter(prefix="/ledger-invites", tags=["ledger-invites"])
InviteCode = Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


@router.get("")
async def list_ledgers(actor: Actor, db: Database) -> ApiResponse[Items[LedgerSummary]]:
    return ApiResponse(data=Items(items=await ledger_service.list_ledgers(db, actor)))


@router.post("")
async def create_ledger(body: LedgerCreate, actor: Actor, db: Database) -> ApiResponse[LedgerSummary]:
    return ApiResponse(data=await ledger_service.create(db, actor, body))


@router.get("/{ledger_id}")
async def ledger_detail(ledger_id: LedgerId, actor: Actor, db: Database) -> ApiResponse[LedgerDetail]:
    return ApiResponse(data=await ledger_service.detail(db, actor, ledger_id))


@router.patch("/{ledger_id}")
async def update_ledger(
    ledger_id: LedgerId, body: LedgerUpdate, actor: Actor, db: Database,
) -> ApiResponse[LedgerSummary]:
    return ApiResponse(data=await ledger_service.update(db, actor, ledger_id, body))


@router.post("/{ledger_id}/invites")
async def create_invite(
    ledger_id: LedgerId, actor: Actor, db: Database, response: Response, body: InviteCreate | None = None,
) -> ApiResponse[LedgerInvite]:
    response.headers["Cache-Control"] = "no-store"
    return ApiResponse(data=await ledger_service.create_invite(db, actor, ledger_id, body or InviteCreate()))


@invites.get("/{code}")
async def preview_invite(code: InviteCode, actor: Actor, db: Database, response: Response) -> ApiResponse[LedgerInvitePreview]:
    response.headers["Cache-Control"] = "no-store"
    return ApiResponse(data=await ledger_service.preview(db, actor, code))


@invites.post("/{code}/join")
async def join_ledger(code: InviteCode, actor: Actor, db: Database, response: Response) -> ApiResponse[LedgerSummary]:
    response.headers["Cache-Control"] = "no-store"
    return ApiResponse(data=await ledger_service.join(db, actor, code))


@router.patch("/{ledger_id}/members/{user_id}")
async def update_member(
    ledger_id: LedgerId, user_id: ResourceId, body: MemberUpdate, actor: Actor, db: Database,
) -> ApiResponse[LedgerMember]:
    return ApiResponse(data=await ledger_service.update_role(db, actor, ledger_id, user_id, body.role))


@router.delete("/{ledger_id}/members/{user_id}")
async def remove_member(
    ledger_id: LedgerId, user_id: ResourceId, actor: Actor, db: Database,
) -> ApiResponse[MemberRemoval]:
    await ledger_service.remove(db, actor, ledger_id, user_id)
    return ApiResponse(data=MemberRemoval(user_id=user_id))


@router.post("/{ledger_id}/leave")
async def leave_ledger(ledger_id: LedgerId, actor: Actor, db: Database) -> ApiResponse[LedgerDeparture]:
    await ledger_service.depart(db, actor, ledger_id)
    return ApiResponse(data=LedgerDeparture(ledger_id=ledger_id))


router.include_router(ledger_expenses.router, prefix="/{ledger_id}")
router.include_router(ledger_catalog.router, prefix="/{ledger_id}")
router.include_router(ledger_calendar.router, prefix="/{ledger_id}")
router.include_router(ledger_statistics.router, prefix="/{ledger_id}")
