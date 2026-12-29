import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from weakref import finalize

from fastapi import Request
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.config import Settings
from app.core.exceptions import ApiError


@contextmanager
def connection_args(settings: Settings, *, migration: bool = False) -> Iterator[dict[str, Any]]:
    settings.validate_database()
    modes = {"disabled": "disable", "required": "require", "verify_ca": "verify-ca", "verify_identity": "verify-full"}
    timeout = 120_000 if migration else settings.statement_timeout_ms
    args: dict[str, Any] = {
        "sslmode": modes[settings.db_ssl_mode],
        "connect_timeout": settings.connect_timeout,
        "options": f"-c timezone=UTC -c statement_timeout={timeout} -c lock_timeout=5000",
    }
    ca = settings.db_ssl_ca.strip()
    temporary = None
    try:
        if ca and not ca.startswith("-----BEGIN CERTIFICATE-----"):
            path = Path(ca).resolve()
            if not path.is_file():
                raise RuntimeError("DB_SSL_CA must be a readable CA file or PEM")
            # Some Windows libpq builds cannot open Unicode paths directly.
            if sys.platform == "win32" and not str(path).isascii():
                ca = path.read_text(encoding="ascii")
            else:
                args["sslrootcert"] = str(path)
                ca = ""
        if ca:
            # Close the Windows handle before libpq reopens the CA for each connection.
            with NamedTemporaryFile(mode="w", encoding="ascii", suffix=".pem", delete=False) as pem:
                temporary = Path(pem.name)
                pem.write(ca.replace("\\n", "\n") + "\n")
            args["sslrootcert"] = str(temporary)
        yield args
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def create_engine(settings: Settings) -> AsyncEngine | None:
    if not settings.db_url:
        return None
    with ExitStack() as stack:
        args = stack.enter_context(connection_args(settings))
        engine = create_async_engine(
            make_url(settings.db_url.get_secret_value()),
            isolation_level="READ COMMITTED",
            pool_size=settings.pool_size,
            max_overflow=settings.max_overflow,
            pool_timeout=settings.pool_timeout,
            pool_recycle=settings.pool_recycle,
            pool_pre_ping=True,
            hide_parameters=True,
            connect_args=args,
        )
        cleanup = finalize(engine.sync_engine, stack.pop_all().close)
        event.listen(engine.sync_engine, "engine_disposed", lambda _: cleanup())
        return engine


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = getattr(request.app.state, "sessions", None)
    if factory is None:
        if request.url.path.endswith("/health/ready"):
            raise ApiError(503, 50000, "数据库尚未就绪")
        raise ApiError(500, 50000, "数据库配置不完整")
    async with factory() as session:
        yield session
