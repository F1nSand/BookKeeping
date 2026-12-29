from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import async_sessionmaker
from starlette.routing import Route

from app.api.v1.router import router
from app.core.config import get_settings
from app.core.context import RequestContextMiddleware
from app.core.exceptions import register_error_handlers
from app.core.logging import configure_logging
from app.core.rate_limit import LoginRateLimiter
from app.db.session import create_engine
from app.mcp.server import create_mcp_runtime


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.validate_startup()
    configure_logging(debug=settings.debug)
    engine = create_engine(settings)
    try:
        app.state.sessions = async_sessionmaker(engine, expire_on_commit=False) if engine else None
        async with AsyncExitStack() as stack:
            client = await stack.enter_async_context(httpx.AsyncClient(
                timeout=5.0, trust_env=False,
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            ))
            app.state.wechat_client = client
            mcp_runtime = getattr(app.state, "mcp_runtime", None)
            if mcp_runtime is not None:
                await stack.enter_async_context(mcp_runtime.session_manager.run())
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
    if settings.mcp_enabled:
        mcp_runtime = create_mcp_runtime(app, settings)
        app.state.mcp_runtime = mcp_runtime
        for path in ("/mcp", "/mcp/"):
            app.router.routes.append(
                Route(path, endpoint=mcp_runtime.asgi_app, methods=["GET", "POST", "DELETE"], include_in_schema=False),
            )
    else:
        app.state.mcp_runtime = None
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Mcp-Session-Id", "MCP-Protocol-Version"],
            expose_headers=["X-Request-ID", "Mcp-Session-Id"],
        )
    app.add_middleware(RequestContextMiddleware)
    return app


app = create_app()
