import logging
from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.core.context import request_id

logger = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(self, status: int, code: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def error_response(error: ApiError, headers: Mapping[str, str] | None = None) -> JSONResponse:
    response_headers = dict(headers or {})
    if error.status == 401 and not any(key.lower() == "www-authenticate" for key in response_headers):
        response_headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        status_code=error.status,
        content={"code": error.code, "message": error.message, "data": None, "request_id": request_id()},
        headers=response_headers,
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(_request: Request, error: ApiError) -> JSONResponse:
        return error_response(error)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError) -> JSONResponse:
        return error_response(ApiError(400, 40001, "请求参数校验失败"))

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, error: HTTPException) -> JSONResponse:
        codes = {401: 40101, 403: 40301, 404: 40401, 409: 40901, 429: 42901}
        code = 50000 if error.status_code >= 500 else codes.get(error.status_code, 40001)
        message = "服务暂不可用" if error.status_code >= 500 else str(error.detail)
        return error_response(ApiError(error.status_code, code, message), error.headers)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(_request: Request, _error: SQLAlchemyError) -> JSONResponse:
        logger.exception("database_error", extra={"request_id": request_id()})
        return error_response(ApiError(500, 50000, "数据库操作失败"))
