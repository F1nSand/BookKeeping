from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ApiError
from app.core.principal import Principal


@dataclass(frozen=True)
class McpAuthContext:
    token_id: int
    principal: Principal
    default_ledger_id: int | None


mcp_auth_var: ContextVar[McpAuthContext | None] = ContextVar("mcp_auth", default=None)
mcp_sessions_var: ContextVar[async_sessionmaker[AsyncSession] | None] = ContextVar("mcp_sessions", default=None)


def current_auth() -> McpAuthContext:
    auth = mcp_auth_var.get()
    if auth is None:
        raise ApiError(401, 40101, "MCP 认证信息缺失")
    return auth


@asynccontextmanager
async def open_mcp_db() -> AsyncIterator[AsyncSession]:
    sessions = mcp_sessions_var.get()
    if sessions is None:
        raise ApiError(503, 50000, "数据库服务尚未就绪")
    async with sessions() as session:
        yield session
