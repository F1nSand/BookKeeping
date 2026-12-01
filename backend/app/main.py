from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.v1.router import router
from app.core.config import get_settings
from app.core.context import RequestContextMiddleware
from app.core.exceptions import register_error_handlers
from app.core.logging import configure_logging
from app.core.rate_limit import LoginRateLimiter
from app.db.session import create_engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.validate_startup()
    configure_logging(debug=settings.debug)
    engine = create_engine(settings)
    try:
        app.state.sessions = async_sessionmaker(engine, expire_on_commit=False) if engine else None
        async with httpx.AsyncClient(
            timeout=5.0, trust_env=False,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        ) as client:
            app.state.wechat_client = client
            yield
    finally:
        app.state.sessions = None
        app.state.wechat_client = None
        if engine is not None:
            await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    docs_enabled = settings.docs_enabled if settings.docs_enabled is not None else settings.env != "production"
    app = FastAPI(
        title="快速记账助手 API", version="1.0.0", lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.login_limiter = LoginRateLimiter()
    register_error_handlers(app)
    app.include_router(router)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
            expose_headers=["X-Request-ID"],
        )
    app.add_middleware(RequestContextMiddleware)
    return app


app = create_app()
