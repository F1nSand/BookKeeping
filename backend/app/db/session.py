from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.exceptions import ApiError


@lru_cache
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    db_url = get_settings().db_url
    if db_url is None or not db_url.get_secret_value():
        raise ApiError(500, 50000, "数据库配置不完整")

    engine = create_async_engine(db_url.get_secret_value(), pool_pre_ping=True, hide_parameters=True)
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_db_session() -> AsyncIterator[AsyncSession]:
    async with get_session_factory()() as session:
        yield session
