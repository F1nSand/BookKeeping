from secrets import token_urlsafe

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.core.principal import LedgerContext, Principal
from app.db.uow import ledger_read
from app.repositories import ledger_management as repo
from app.repositories.ledgers import authorize, leave, require_active_user
from app.schemas.ledger import (
    InviteCreate,
    LedgerCreate,
    LedgerDetail,
    LedgerInvite,
    LedgerInvitePreview,
    LedgerMember,
    LedgerSummary,
    LedgerUpdate,
    Role,
)


async def list_ledgers(db: AsyncSession, actor: Principal) -> list[LedgerSummary]:
    await require_active_user(db, actor.user_id)
    return await repo.list_ledgers(db, actor.user_id)


async def detail(db: AsyncSession, actor: Principal, ledger_id: int) -> LedgerDetail:
    async with ledger_read(db, actor, ledger_id):
        return LedgerDetail(
            ledger=await repo.summary(db, actor.user_id, ledger_id),
            members=await repo.members(db, ledger_id, actor.user_id),
        )


async def create(db: AsyncSession, actor: Principal, body: LedgerCreate) -> LedgerSummary:
    async with db.begin():
        await require_active_user(db, actor.user_id, write=True)
        ledger_id = await repo.create(db, actor.user_id, body.name, body.timezone)
        return await repo.summary(db, actor.user_id, ledger_id)


async def _manage(db: AsyncSession, actor: Principal, ledger_id: int, *, admin: bool = True) -> LedgerContext:
    await authorize(db, actor, ledger_id, admin=admin)
    await repo.lock(db, ledger_id)
    ledger = await authorize(db, actor, ledger_id, write=True, admin=admin)
    if not ledger.shared:
        raise ApiError(403, 40301, "仅共享账本支持此操作")
    return ledger


async def update(db: AsyncSession, actor: Principal, ledger_id: int, body: LedgerUpdate) -> LedgerSummary:
    async with db.begin():
        await _manage(db, actor, ledger_id)
        if body.model_fields_set:
            await repo.update(db, ledger_id, body.name, body.timezone)
        return await repo.summary(db, actor.user_id, ledger_id)


async def create_invite(
    db: AsyncSession, actor: Principal, ledger_id: int, body: InviteCreate,
) -> LedgerInvite:
    async with db.begin():
        await _manage(db, actor, ledger_id)
        for _ in range(3):
            row = await repo.create_invite(
                db, ledger_id, actor.user_id, token_urlsafe(18), body.expires_in_hours, body.max_uses,
            )
            if row is not None:
                return LedgerInvite.model_validate(row)
        raise ApiError(500, 50000, "邀请码暂不可用")


async def _valid_invite(db: AsyncSession, actor: Principal, code: str, *, joining: bool = False):
    row = await repo.invite(db, code, actor.user_id, joining=joining)
    if row is None:
        raise ApiError(404, 40401, "邀请码不存在")
    if row["inactive"] or (row["exhausted"] and not row["already_member"]):
        raise ApiError(400, 40002, "邀请已失效，请联系管理员重新分享")
    return row


async def preview(db: AsyncSession, actor: Principal, code: str) -> LedgerInvitePreview:
    await require_active_user(db, actor.user_id)
    return LedgerInvitePreview.model_validate(await _valid_invite(db, actor, code))


async def join(db: AsyncSession, actor: Principal, code: str) -> LedgerSummary:
    async with db.begin():
        await require_active_user(db, actor.user_id, write=True)
        ledger_id = await repo.invite_ledger(db, code)
        if ledger_id is None:
            raise ApiError(404, 40401, "邀请码不存在")
        await repo.lock(db, ledger_id)
        invite = await _valid_invite(db, actor, code, joining=True)
        if not invite["already_member"]:
            await repo.join(db, ledger_id, actor.user_id, invite["id"])
        return await repo.summary(db, actor.user_id, ledger_id)


async def update_role(
    db: AsyncSession, actor: Principal, ledger_id: int, user_id: int, role: Role,
) -> LedgerMember:
    async with db.begin():
        await _manage(db, actor, ledger_id)
        members = await repo.members(db, ledger_id, actor.user_id)
        target = _member(members, user_id)
        if target.role == "admin" and role == "member":
            if sum(member.role == "admin" for member in members) == 1:
                raise ApiError(409, 40902, "请先指定其他成员为管理员后再取消管理员身份")
            await repo.revoke_invites(db, ledger_id, user_id)
        await repo.set_role(db, ledger_id, user_id, role)
        return target.model_copy(update={"role": role})


def _member(members: list[LedgerMember], user_id: int) -> LedgerMember:
    target = next((member for member in members if member.user_id == user_id), None)
    if target is None:
        raise ApiError(404, 40401, "成员不存在")
    return target


async def remove(db: AsyncSession, actor: Principal, ledger_id: int, user_id: int) -> None:
    async with db.begin():
        await _manage(db, actor, ledger_id)
        if actor.user_id == user_id:
            raise ApiError(403, 40301, "请使用退出账本操作")
        _member(await repo.members(db, ledger_id, actor.user_id), user_id)
        await leave(db, ledger_id, user_id)
        await repo.revoke_invites(db, ledger_id, user_id)


async def depart(db: AsyncSession, actor: Principal, ledger_id: int) -> None:
    async with db.begin():
        ledger = await _manage(db, actor, ledger_id, admin=False)
        members = await repo.members(db, ledger_id, actor.user_id)
        if ledger.role == "admin" and len(members) > 1 and sum(member.role == "admin" for member in members) == 1:
            raise ApiError(409, 40902, "请先指定其他成员为管理员后再退出")
        await leave(db, ledger_id, actor.user_id)
        await repo.revoke_invites(db, ledger_id, None if len(members) == 1 else actor.user_id)
