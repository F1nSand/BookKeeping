from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastapi import Depends, Path, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import ApiError
from app.core.principal import LedgerContext, Principal
from app.core.security import decode_user_id, signing_key
from app.db.session import get_db_session
from app.db.uow import ledger_read
from app.schemas.user import UserProfile
from app.services import user_service

bearer = HTTPBearer(auto_error=False)
Database = Annotated[AsyncSession, Depends(get_db_session)]
AppSettings = Annotated[Settings, Depends(get_settings)]


async def authenticated_principal(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    settings: AppSettings,
) -> Principal:
    if credentials is None:
        raise ApiError(401, 40101, "请先登录")
    user_id = decode_user_id(credentials.credentials, signing_key(settings))
    request.state.user_id = user_id
    return Principal(user_id)


Actor = Annotated[Principal, Depends(authenticated_principal)]


async def active_user(actor: Actor, db: Database) -> UserProfile:
    return await user_service.get_profile(db, actor.user_id)


async def personal_ledger(actor: Actor, db: Database) -> AsyncIterator[LedgerContext]:
    async with ledger_read(db, actor) as ledger:
        yield ledger


LedgerId = Annotated[int, Path(ge=1, le=2**63 - 1)]


async def selected_ledger(actor: Actor, db: Database, ledger_id: LedgerId) -> AsyncIterator[LedgerContext]:
    async with ledger_read(db, actor, ledger_id) as ledger:
        yield ledger


SelectedLedger = Annotated[LedgerContext, Depends(selected_ledger)]


async def wechat_client(request: Request) -> httpx.AsyncClient:
    client = getattr(request.app.state, "wechat_client", None)
    if client is None:
        raise ApiError(500, 50000, "微信登录服务暂不可用")
    return client


CurrentUser = Annotated[UserProfile, Depends(active_user)]
PersonalLedger = Annotated[LedgerContext, Depends(personal_ledger)]
WeChatClient = Annotated[httpx.AsyncClient, Depends(wechat_client)]
