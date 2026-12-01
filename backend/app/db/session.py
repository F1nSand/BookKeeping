from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.config import Settings
from app.core.exceptions import ApiError


def create_engine(settings: Settings) -> AsyncEngine | None:
    if not settings.db_url:
        return None
    url = make_url(settings.db_url.get_secret_value())
    previous = url.query.get('options', '')
    if isinstance(previous, tuple):
        previous = ' '.join(previous)
    options = f'{previous} -c statement_timeout={settings.statement_timeout_ms}'.strip()
    return create_async_engine(
        url,
        pool_size=settings.pool_size,
        max_overflow=settings.max_overflow,
        pool_timeout=settings.pool_timeout,
        pool_recycle=settings.pool_recycle,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"options": options},
    )


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = getattr(request.app.state, "sessions", None)
    if factory is None:
        if request.url.path.endswith("/health/ready"):
            raise ApiError(503, 50000, "数据库尚未就绪")
        raise ApiError(500, 50000, "数据库配置不完整")
    async with factory() as session:
        yield session
