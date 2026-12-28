import ssl
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.config import Settings
from app.core.exceptions import ApiError


def build_ssl_context(settings: Settings) -> ssl.SSLContext | None:
    if settings.db_ssl_mode == "disabled":
        return None
    if settings.db_ssl_mode == "required":
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context
    ca = settings.db_ssl_ca.strip()
    if ca:
        if "-----BEGIN " in ca:
            context = ssl.create_default_context(cadata=ca.replace("\\n", "\n"))
        else:
            context = ssl.create_default_context(cafile=ca)
    else:
        context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = settings.db_ssl_mode == "verify_identity"
    return context


def create_engine(settings: Settings) -> AsyncEngine | None:
    if not settings.db_url:
        return None
    url = make_url(settings.db_url.get_secret_value())
    connect_args: dict[str, Any] = {
        "init_command": (
            "SET SESSION time_zone = '+00:00', "
            f"SESSION max_execution_time = {settings.statement_timeout_ms}, "
            "SESSION innodb_lock_wait_timeout = 5"
        ),
    }
    ssl_context = build_ssl_context(settings)
    if ssl_context is not None:
        connect_args["ssl"] = ssl_context
    return create_async_engine(
        url,
        isolation_level="READ COMMITTED",
        pool_size=settings.pool_size,
        max_overflow=settings.max_overflow,
        pool_timeout=settings.pool_timeout,
        pool_recycle=settings.pool_recycle,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args=connect_args,
    )


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = getattr(request.app.state, "sessions", None)
    if factory is None:
        if request.url.path.endswith("/health/ready"):
            raise ApiError(503, 50000, "数据库尚未就绪")
        raise ApiError(500, 50000, "数据库配置不完整")
    async with factory() as session:
        yield session
