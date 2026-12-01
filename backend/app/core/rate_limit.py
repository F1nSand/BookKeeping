from collections import OrderedDict
from time import monotonic
from typing import Annotated

from fastapi import Depends, Request

from app.core.config import Settings, get_settings
from app.core.exceptions import ApiError


class LoginRateLimiter:
    def __init__(self) -> None:
        self.entries: OrderedDict[str, tuple[int, float]] = OrderedDict()

    def check(self, ip: str, limit: int) -> None:
        now = monotonic()
        while self.entries and next(iter(self.entries.values()))[1] <= now:
            self.entries.popitem(last=False)
        entry = self.entries.get(ip)
        if entry is None:
            if len(self.entries) >= 4096:
                raise ApiError(429, 42901, "微信登录请求过于频繁")
            self.entries[ip] = (1, now + 60)
            return
        count, until = entry
        if count >= limit:
            raise ApiError(429, 42901, "微信登录请求过于频繁")
        self.entries[ip] = (count + 1, until)


async def throttle_login(request: Request, settings: Annotated[Settings, Depends(get_settings)]) -> None:
    if settings.login_rate_limit and request.client:
        request.app.state.login_limiter.check(request.client.host, settings.login_rate_limit)
