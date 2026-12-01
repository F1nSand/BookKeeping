from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Principal:
    user_id: int
    scopes: frozenset[str] = frozenset({"read", "write"})
    source: Literal["miniprogram", "mcp", "import"] = "miniprogram"


@dataclass(frozen=True)
class LedgerContext:
    id: int
    principal: Principal
    timezone: str
    shared: bool = False
    role: Literal["admin", "member"] = "admin"
