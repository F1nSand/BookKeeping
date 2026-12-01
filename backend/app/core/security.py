from datetime import UTC, datetime, timedelta

import jwt

from app.core.config import Settings
from app.core.exceptions import ApiError

TOKEN_TTL_SECONDS = 604800
TOKEN_ALGORITHM = "HS256"


def signing_key(settings: Settings) -> str:
    key = settings.jwt_secret.get_secret_value() if settings.jwt_secret else ""
    if len(key.encode("utf-8")) < 32:
        raise ApiError(500, 50000, "登录服务配置不完整")
    return key


def issue_access_token(user_id: int, key: str) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {"sub": str(user_id), "iat": now, "exp": now + timedelta(seconds=TOKEN_TTL_SECONDS)},
        key,
        algorithm=TOKEN_ALGORITHM,
    )


def decode_user_id(token: str, key: str) -> int:
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=[TOKEN_ALGORITHM],
            options={"require": ["sub", "iat", "exp"]},
        )
        subject = claims["sub"]
        if not isinstance(subject, str) or not subject.isascii() or not subject.isdecimal():
            raise ValueError("Invalid subject")
        user_id = int(subject)
        if not 0 < user_id <= 2**63 - 1:
            raise ValueError("Invalid user ID")
    except (jwt.InvalidTokenError, ValueError) as error:
        raise ApiError(401, 40101, "登录凭证无效或已过期") from error
    return user_id
