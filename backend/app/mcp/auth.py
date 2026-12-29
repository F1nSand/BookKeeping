from collections import OrderedDict
from time import monotonic

from fastapi import FastAPI
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.context import request_id
from app.mcp.context import McpAuthContext, mcp_auth_var, mcp_sessions_var
from app.services import api_token_service


class McpRateLimiter:
    def __init__(self) -> None:
        self.entries: OrderedDict[int, tuple[int, float]] = OrderedDict()

    def allow(self, token_id: int, limit: int) -> bool:
        if limit <= 0:
            return True
        now = monotonic()
        while self.entries and next(iter(self.entries.values()))[1] <= now:
            self.entries.popitem(last=False)
        entry = self.entries.get(token_id)
        if entry is None:
            if len(self.entries) >= 4096:
                return False
            self.entries[token_id] = (1, now + 60.0)
            return True
        count, until = entry
        if count >= limit:
            return False
        self.entries[token_id] = (count + 1, until)
        return True


def _json_error(status_code: int, code: int, message: str, *, www_authenticate: bool = False) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if www_authenticate:
        headers["WWW-Authenticate"] = 'Bearer realm="quick-bookkeeping-mcp"'
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message, "data": None, "request_id": request_id()},
        headers=headers,
    )


def _extract_bearer(scope: Scope) -> str | None:
    auth_header = Headers(scope=scope).get("authorization", "").strip()
    if not auth_header:
        return None
    scheme, _, credential = auth_header.partition(" ")
    if scheme.lower() != "bearer" or not credential.strip():
        return None
    return credential.strip()


class McpAuthMiddleware:
    def __init__(self, mcp_app: ASGIApp, app: FastAPI, *, rate_limit: int) -> None:
        self.mcp_app = mcp_app
        self.app = app
        self.rate_limit = rate_limit
        self.limiter = McpRateLimiter()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.mcp_app(scope, receive, send)
            return

        token = _extract_bearer(scope)
        if token is None or not api_token_service.is_pat_format(token):
            response = _json_error(
                401, 40101, "请提供有效的 MCP 访问密钥（Authorization: Bearer qb_pat_...）",
                www_authenticate=True,
            )
            await response(scope, receive, send)
            return

        sessions = getattr(self.app.state, "sessions", None)
        if sessions is None:
            response = _json_error(503, 50000, "数据库服务尚未就绪")
            await response(scope, receive, send)
            return

        async with sessions() as db:
            authenticated = await api_token_service.authenticate_pat(db, token)
        if authenticated is None:
            response = _json_error(
                401, 40101, "MCP 密钥无效、已过期或已吊销",
                www_authenticate=True,
            )
            await response(scope, receive, send)
            return

        if not self.limiter.allow(authenticated.token_id, self.rate_limit):
            response = _json_error(429, 42901, "MCP 请求过于频繁，请稍后重试")
            await response(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        if isinstance(state, dict):
            state["user_id"] = authenticated.principal.user_id

        auth_ctx = McpAuthContext(
            token_id=authenticated.token_id,
            principal=authenticated.principal,
            default_ledger_id=authenticated.default_ledger_id,
        )
        auth_token = mcp_auth_var.set(auth_ctx)
        sessions_token = mcp_sessions_var.set(sessions)
        forwarded_scope = dict(scope)
        forwarded_scope["path"] = "/mcp"
        forwarded_scope["raw_path"] = b"/mcp"
        forwarded_scope["root_path"] = ""
        try:
            await self.mcp_app(forwarded_scope, receive, send)
        finally:
            mcp_sessions_var.reset(sessions_token)
            mcp_auth_var.reset(auth_token)
