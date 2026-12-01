import logging
import re
from contextvars import ContextVar
from time import monotonic
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
logger = logging.getLogger("app.requests")


def request_id() -> str:
    return request_id_var.get() or f"req_{uuid4().hex}"


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        supplied = Headers(scope=scope).get("x-request-id", "")
        token = request_id_var.set(supplied if re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", supplied) else request_id())
        started = monotonic()
        status = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id()
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            logger.exception("unexpected_error", extra={"request_id": request_id()})
            if response_started:
                raise
            response = JSONResponse(
                status_code=500,
                content={"code": 50000, "message": "服务暂不可用", "data": None, "request_id": request_id()},
            )
            await response(scope, receive, send_with_id)
        finally:
            route = scope.get("route")
            logger.info("request", extra={
                "request_id": request_id(), "method": scope["method"],
                "path": getattr(route, "path", None), "status": status,
                "latency_ms": round((monotonic() - started) * 1000, 2),
                "user_id": scope.get("state", {}).get("user_id"),
            })
            request_id_var.reset(token)
