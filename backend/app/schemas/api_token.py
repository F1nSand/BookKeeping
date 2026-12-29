from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.schemas.catalog import ResourceId

ApiTokenScope = Literal["read", "write"]
ApiTokenStatus = Literal["active", "revoked", "expired"]
TokenName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


def _default_scopes() -> list[ApiTokenScope]:
    return ["read", "write"]


class ApiTokenCreate(BaseModel):
    name: TokenName
    scopes: list[ApiTokenScope] = Field(default_factory=_default_scopes)
    default_ledger_id: ResourceId | None = None
    expires_in_days: Annotated[int, Field(strict=True, ge=1, le=365)] | None = 90

    @field_validator("scopes")
    @classmethod
    def normalize_scopes(cls, values: list[ApiTokenScope]) -> list[ApiTokenScope]:
        ordered: list[ApiTokenScope] = []
        if "read" in values or "write" in values:
            ordered.append("read")
        if "write" in values:
            ordered.append("write")
        if not ordered:
            raise ValueError("At least one scope is required")
        return ordered


class ApiTokenUpdate(BaseModel):
    name: TokenName | None = None
    default_ledger_id: ResourceId | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> "ApiTokenUpdate":
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("Token name cannot be null")
        return self


class ApiTokenItem(BaseModel):
    id: int
    name: str
    token_prefix: str
    scopes: list[ApiTokenScope]
    default_ledger_id: int | None
    default_ledger_name: str | None = None
    default_ledger_kind: Literal["personal", "shared"] | None = None
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    status: ApiTokenStatus


class ApiTokenCreated(ApiTokenItem):
    token: str
    mcp_endpoint: str = ""


class ApiTokenList(BaseModel):
    items: list[ApiTokenItem]
    mcp_endpoint: str = ""


class ApiTokenRevocation(BaseModel):
    revoked: Literal[True] = True
    id: int
