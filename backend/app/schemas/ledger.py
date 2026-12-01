from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

Role = Literal["admin", "member"]
LedgerName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
Timezone = Annotated[str, Field(min_length=1, max_length=64)]


class LedgerCreate(BaseModel):
    name: LedgerName
    timezone: Timezone = "Asia/Shanghai"

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise ValueError("Invalid timezone") from error
        return value


class LedgerUpdate(BaseModel):
    name: LedgerName | None = None
    timezone: Timezone | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> "LedgerUpdate":
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError("Ledger fields cannot be null")
        if self.timezone is not None:
            LedgerCreate.valid_timezone(self.timezone)
        return self


class LedgerSummary(BaseModel):
    id: int
    kind: Literal["personal", "shared"]
    name: str
    timezone: str
    role: Role
    member_count: int


class LedgerMember(BaseModel):
    user_id: int
    nickname: str
    role: Role
    is_self: bool


class LedgerDetail(BaseModel):
    ledger: LedgerSummary
    members: list[LedgerMember]


class InviteCreate(BaseModel):
    expires_in_hours: Annotated[int, Field(strict=True, ge=1, le=720)] = 72
    max_uses: Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)] | None = None


class LedgerInvite(BaseModel):
    code: str
    expires_at: datetime
    max_uses: int | None
    used_count: int


class LedgerInvitePreview(BaseModel):
    ledger_id: int
    ledger_name: str
    member_count: int
    inviter_nickname: str
    already_member: bool
    expires_at: datetime


class MemberUpdate(BaseModel):
    role: Role


class MemberRemoval(BaseModel):
    removed: Literal[True] = True
    user_id: int


class LedgerDeparture(BaseModel):
    left: Literal[True] = True
    ledger_id: int
