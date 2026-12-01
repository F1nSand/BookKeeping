import httpx
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import ApiError
from app.core.security import TOKEN_TTL_SECONDS, issue_access_token, signing_key
from app.schemas.user import LoginResult, LoginUser

WECHAT_SESSION_URL = "https://api.weixin.qq.com/sns/jscode2session"


class WeChatSession(BaseModel):
    openid: str | None = Field(default=None, min_length=1, max_length=64)
    unionid: str | None = Field(default=None, min_length=1, max_length=64)
    errcode: int = 0


async def exchange_code(code: str, settings: Settings) -> WeChatSession:
    app_secret = settings.wx_secret.get_secret_value() if settings.wx_secret else ""
    if not settings.wx_appid or not app_secret:
        raise ApiError(500, 50000, "微信登录服务配置不完整")

    try:
        async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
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
        raise ApiError(500, 50000, "微信登录服务暂不可用") from error

    if session.errcode in (40029, 40163):
        raise ApiError(400, 40001, "微信登录凭证无效，请重新登录")
    if session.errcode == 45011:
        raise ApiError(429, 42901, "微信登录请求过于频繁")
    if session.errcode or not session.openid:
        raise ApiError(500, 50000, "微信登录服务暂不可用")
    return session


async def login(code: str, settings: Settings, db: AsyncSession) -> LoginResult:
    key = signing_key(settings)
    identity = await exchange_code(code, settings)

    async with db.begin():
        result = await db.execute(
            text("""
                INSERT INTO users (wx_openid, wx_unionid)
                VALUES (:openid, :unionid)
                ON CONFLICT (wx_openid) DO NOTHING
                RETURNING id, nickname, timezone
            """),
            {"openid": identity.openid, "unionid": identity.unionid},
        )
        row = result.mappings().one_or_none()
        is_new_user = row is not None
        if is_new_user:
            await db.execute(
                text("""
                    INSERT INTO tags (user_id, name, default_category_id)
                    SELECT :user_id, name, default_category_id
                    FROM system_tag_templates
                    ORDER BY sort_order, id
                """),
                {"user_id": row["id"]},
            )
        else:
            result = await db.execute(
                text("""
                    SELECT id, nickname, timezone
                    FROM users
                    WHERE wx_openid = :openid AND deleted_at IS NULL
                """),
                {"openid": identity.openid},
            )
            row = result.mappings().one_or_none()
            if row is None:
                raise ApiError(403, 40301, "该账号不可用")

        user = LoginUser.model_validate(row)

    return LoginResult(
        user=user,
        is_new_user=is_new_user,
        access_token=issue_access_token(user.id, key),
        expires_in=TOKEN_TTL_SECONDS,
    )
