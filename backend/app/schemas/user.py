from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    Field,
    HttpUrl,
    StringConstraints,
    field_validator,
    model_validator,
)

LoginCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


class LoginRequest(BaseModel):
    code: LoginCode


class LoginUser(BaseModel):
    id: int
    nickname: str
    timezone: str


class LoginResult(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    is_new_user: bool
    user: LoginUser


class UserProfile(LoginUser):
    avatar_url: str
    created_at: datetime


class UserUpdate(BaseModel):
    nickname: str | None = Field(default=None, max_length=64)
    avatar_url: HttpUrl | Literal[""] | None = Field(default=None)
    timezone: str | None = Field(default=None, max_length=64)

    @field_validator("avatar_url")
    @classmethod
    def validate_avatar_length(cls, value: HttpUrl | Literal[""] | None):
        if value is not None and len(str(value)) > 512:
            raise ValueError("Avatar URL too long")
        return value

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                ZoneInfo(value)
            except (ValueError, ZoneInfoNotFoundError) as error:
                raise ValueError("Invalid IANA timezone") from error
        return value

    @model_validator(mode="after")
    def reject_null_updates(self):
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Profile fields cannot be null")
        return self
