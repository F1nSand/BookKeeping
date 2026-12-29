import hashlib
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.core.principal import Principal
from app.repositories import api_tokens as repo
from app.repositories.ledgers import authorize, require_active_user
from app.schemas.api_token import (
    ApiTokenCreate,
    ApiTokenCreated,
    ApiTokenItem,
    ApiTokenList,
    ApiTokenUpdate,
)

PAT_PREFIX = "qb_pat_"
MAX_ACTIVE_TOKENS_PER_USER = 10


def hash_pat(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def is_pat_format(raw_token: str) -> bool:
    return (
        raw_token.startswith(PAT_PREFIX)
        and 24 <= len(raw_token) <= 128
        and raw_token.isascii()
        and not any(ch.isspace() for ch in raw_token)
    )


def generate_pat() -> tuple[str, str, str]:
    raw_token = f"{PAT_PREFIX}{token_urlsafe(32)}"
    return raw_token, raw_token[:14], hash_pat(raw_token)


async def list_tokens(db: AsyncSession, actor: Principal, *, mcp_endpoint: str = "") -> ApiTokenList:
    await require_active_user(db, actor.user_id)
    items = await repo.list_for_user(db, actor.user_id)
    return ApiTokenList(items=items, mcp_endpoint=mcp_endpoint)


async def create_token(
    db: AsyncSession, actor: Principal, body: ApiTokenCreate, *, mcp_endpoint: str = "",
) -> ApiTokenCreated:
    async with db.begin():
        await require_active_user(db, actor.user_id, write=True)
        if await repo.count_active(db, actor.user_id) >= MAX_ACTIVE_TOKENS_PER_USER:
            raise ApiError(409, 40902, f"最多同时保留 {MAX_ACTIVE_TOKENS_PER_USER} 个有效密钥，请先吊销不用的密钥")
        if body.default_ledger_id is not None:
            await authorize(db, actor, body.default_ledger_id)
        raw_token, prefix, digest = generate_pat()
        expires_at = (
            datetime.now(UTC) + timedelta(days=body.expires_in_days)
            if body.expires_in_days is not None else None
        )
        item = await repo.create(
            db,
            user_id=actor.user_id,
            name=body.name,
            token_prefix=prefix,
            token_hash=digest,
            scopes=",".join(body.scopes),
            default_ledger_id=body.default_ledger_id,
            expires_at=expires_at,
        )
    return ApiTokenCreated(**item.model_dump(), token=raw_token, mcp_endpoint=mcp_endpoint)


async def update_token(
    db: AsyncSession, actor: Principal, token_id: int, body: ApiTokenUpdate,
) -> ApiTokenItem:
    async with db.begin():
        await require_active_user(db, actor.user_id, write=True)
        existing = await repo.get_for_user(db, actor.user_id, token_id, lock=True)
        if existing is None:
            raise ApiError(404, 40401, "密钥不存在")
        if existing.status == "revoked":
            raise ApiError(409, 40901, "已吊销的密钥不可修改")
        update_default = "default_ledger_id" in body.model_fields_set
        if update_default and body.default_ledger_id is not None:
            await authorize(db, actor, body.default_ledger_id)
        updated = await repo.update(
            db,
            actor.user_id,
            token_id,
            name=body.name,
            update_default_ledger=update_default,
            default_ledger_id=body.default_ledger_id,
        )
        if updated is None:
            raise ApiError(404, 40401, "密钥不存在")
        return updated


async def revoke_token(db: AsyncSession, actor: Principal, token_id: int) -> None:
    async with db.begin():
        await require_active_user(db, actor.user_id, write=True)
        if not await repo.revoke(db, actor.user_id, token_id):
            raise ApiError(404, 40401, "密钥不存在")


async def authenticate_pat(db: AsyncSession, raw_token: str) -> repo.AuthenticatedPat | None:
    if not is_pat_format(raw_token):
        return None
    digest = hash_pat(raw_token)
    async with db.begin():
        auth = await repo.authenticate(db, digest)
        if auth is None:
            return None
        await repo.touch_last_used(db, auth.token_id)
        return auth
