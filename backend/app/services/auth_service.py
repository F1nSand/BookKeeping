import logging

import httpx
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.context import request_id
from app.core.exceptions import ApiError
from app.core.security import TOKEN_TTL_SECONDS, issue_access_token, signing_key
from app.repositories import users
from app.schemas.user import LoginResult, LoginUser

WECHAT_SESSION_URL = "https://api.weixin.qq.com/sns/jscode2session"
logger = logging.getLogger(__name__)


def _connection_causes(error: httpx.ConnectError) -> list[dict[str, str | int]]:
    causes: list[dict[str, str | int]] = []
    cause = error.__cause__
    while cause is not None and len(causes) < 6:
        details: dict[str, str | int] = {"type": type(cause).__name__}
        for field in ("errno", "winerror", "verify_code"):
            value = getattr(cause, field, None)
            if isinstance(value, int):
                details[field] = value
        causes.append(details)
        cause = cause.__cause__
    return causes


class WeChatSession(BaseModel):
    openid: str | None = Field(default=None, min_length=1, max_length=64)
    unionid: str | None = Field(default=None, min_length=1, max_length=64)
    errcode: int = 0


async def exchange_code(code: str, settings: Settings, client: httpx.AsyncClient) -> WeChatSession:
    app_secret = settings.wx_secret.get_secret_value() if settings.wx_secret else ""
    if not settings.wx_appid or not app_secret:
        raise ApiError(500, 50000, "微信登录服务配置不完整")

    try:
        response = await client.get(
            WECHAT_SESSION_URL,
            params={
                "appid": settings.wx_appid,
                "secret": app_secret,
                "js_code": code,
                "grant_type": "authorization_code",
            },
        )
        response.raise_for_status()
        session = WeChatSession.model_validate_json(response.content)
    except (httpx.HTTPError, ValidationError) as error:
        logger.warning("wechat_login_upstream_failed", extra={
            "request_id": request_id(),
            "wechat_error_type": type(error).__name__,
            "wechat_http_status": error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None,
            "wechat_connection_causes": _connection_causes(error) if isinstance(error, httpx.ConnectError) else None,
        })
        raise ApiError(500, 50000, "微信登录服务暂不可用") from error

    if session.errcode in (40029, 40163):
        raise ApiError(400, 40001, "微信登录凭证无效，请重新登录")
    if session.errcode == 45011:
        raise ApiError(429, 42901, "微信登录请求过于频繁")
    if session.errcode or not session.openid:
        logger.warning("wechat_login_upstream_rejected", extra={
            "request_id": request_id(),
            "wechat_errcode": session.errcode,
            "wechat_error_type": "wechat_error" if session.errcode else "missing_openid",
        })
        raise ApiError(500, 50000, "微信登录服务暂不可用")
    return session


async def login(code: str, settings: Settings, db: AsyncSession, client: httpx.AsyncClient) -> LoginResult:
    key = signing_key(settings)
    identity = await exchange_code(code, settings, client)
    assert identity.openid is not None

    async with db.begin():
        row = await users.create_login_user(db, identity.openid, identity.unionid)
        is_new_user = row is not None
        if row is None:
            row = await users.active_login_user(db, identity.openid)
        if row is None:
            raise ApiError(403, 40301, "该账号不可用")
        if is_new_user:
            await users.seed_tags(db, row["id"])
        user = LoginUser.model_validate(row)

    return LoginResult(
        user=user, is_new_user=is_new_user,
        access_token=issue_access_token(user.id, key), expires_in=TOKEN_TTL_SECONDS,
    )
