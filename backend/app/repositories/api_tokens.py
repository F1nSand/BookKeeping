from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

from sqlalchemy import text
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.principal import Principal
from app.db.mysql import execute_dml, utc_datetime
from app.schemas.api_token import ApiTokenItem, ApiTokenScope, ApiTokenStatus

TOKEN_SELECT = """
    SELECT t.id, t.name, t.token_prefix, t.scopes, t.default_ledger_id,
           t.expires_at, t.last_used_at, t.revoked_at, t.created_at,
           l.name AS default_ledger_name, l.kind AS default_ledger_kind
    FROM api_tokens t
    LEFT JOIN ledger_members m
      ON m.ledger_id = t.default_ledger_id AND m.user_id = t.user_id AND m.left_at IS NULL
    LEFT JOIN ledgers l
      ON l.id = m.ledger_id AND (l.kind = 'shared' OR l.personal_owner_user_id = t.user_id)
"""


@dataclass(frozen=True)
class AuthenticatedPat:
    token_id: int
    principal: Principal
    default_ledger_id: int | None


def parse_scopes(raw: str) -> list[ApiTokenScope]:
    parsed = {part.strip() for part in raw.split(",") if part.strip()}
    ordered: list[ApiTokenScope] = []
    if "read" in parsed or "write" in parsed:
        ordered.append("read")
    if "write" in parsed:
        ordered.append("write")
    return ordered


def _to_item(row: RowMapping, now: datetime) -> ApiTokenItem:
    expires_at = utc_datetime(row["expires_at"]) if row["expires_at"] is not None else None
    last_used_at = utc_datetime(row["last_used_at"]) if row["last_used_at"] is not None else None
    revoked_at = utc_datetime(row["revoked_at"]) if row["revoked_at"] is not None else None
    created_at = utc_datetime(row["created_at"])
    status: ApiTokenStatus
    if revoked_at is not None:
        status = "revoked"
    elif expires_at is not None and expires_at <= now:
        status = "expired"
    else:
        status = "active"
    kind = cast(Literal["personal", "shared"] | None, row["default_ledger_kind"])
    ledger_name = row["default_ledger_name"]
    if kind == "personal" and not (ledger_name or "").strip():
        ledger_name = "个人账本"
    return ApiTokenItem(
        id=int(row["id"]),
        name=str(row["name"]),
        token_prefix=str(row["token_prefix"]),
        scopes=parse_scopes(str(row["scopes"])),
        default_ledger_id=int(row["default_ledger_id"]) if row["default_ledger_id"] is not None else None,
        default_ledger_name=str(ledger_name) if ledger_name is not None else None,
        default_ledger_kind=kind,
        expires_at=expires_at,
        last_used_at=last_used_at,
        revoked_at=revoked_at,
        created_at=created_at,
        status=status,
    )


async def count_active(db: AsyncSession, user_id: int) -> int:
    count = await db.scalar(text("""
        SELECT COUNT(*) FROM api_tokens
        WHERE user_id = :user_id AND revoked_at IS NULL
          AND (expires_at IS NULL OR expires_at > UTC_TIMESTAMP(6))
    """), {"user_id": user_id})
    return int(count or 0)


async def create(
    db: AsyncSession,
    *,
    user_id: int,
    name: str,
    token_prefix: str,
    token_hash: str,
    scopes: str,
    default_ledger_id: int | None,
    expires_at: datetime | None,
) -> ApiTokenItem:
    naive_expires = expires_at.astimezone(UTC).replace(tzinfo=None) if expires_at is not None else None
    result = await execute_dml(db, text("""
        INSERT INTO api_tokens (user_id, name, token_prefix, token_hash, scopes, default_ledger_id, expires_at)
        VALUES (:user_id, :name, :token_prefix, :token_hash, :scopes, :default_ledger_id, :expires_at)
    """), {
        "user_id": user_id,
        "name": name,
        "token_prefix": token_prefix,
        "token_hash": token_hash,
        "scopes": scopes,
        "default_ledger_id": default_ledger_id,
        "expires_at": naive_expires,
    })
    row = (await db.execute(
        text(TOKEN_SELECT + " WHERE t.id = :id AND t.user_id = :user_id"),
        {"id": result.lastrowid, "user_id": user_id},
    )).mappings().one()
    return _to_item(row, datetime.now(UTC))


async def list_for_user(db: AsyncSession, user_id: int) -> list[ApiTokenItem]:
    rows = (await db.execute(text(TOKEN_SELECT + """
        WHERE t.user_id = :user_id
        ORDER BY (t.revoked_at IS NOT NULL) ASC,
                 (t.expires_at IS NOT NULL AND t.expires_at <= UTC_TIMESTAMP(6)) ASC,
                 t.created_at DESC, t.id DESC
    """), {"user_id": user_id})).mappings().all()
    now = datetime.now(UTC)
    return [_to_item(row, now) for row in rows]


async def get_for_user(db: AsyncSession, user_id: int, token_id: int, *, lock: bool = False) -> ApiTokenItem | None:
    suffix = " FOR UPDATE" if lock else ""
    row = (await db.execute(
        text(TOKEN_SELECT + " WHERE t.id = :token_id AND t.user_id = :user_id" + suffix),
        {"token_id": token_id, "user_id": user_id},
    )).mappings().one_or_none()
    if row is None:
        return None
    return _to_item(row, datetime.now(UTC))


async def update(
    db: AsyncSession,
    user_id: int,
    token_id: int,
    *,
    name: str | None,
    update_default_ledger: bool,
    default_ledger_id: int | None,
) -> ApiTokenItem | None:
    params: dict[str, Any] = {
        "user_id": user_id,
        "token_id": token_id,
        "name": name,
        "update_default_ledger": update_default_ledger,
        "default_ledger_id": default_ledger_id,
    }
    await db.execute(text("""
        UPDATE api_tokens
        SET name = COALESCE(:name, name),
            default_ledger_id = CASE WHEN :update_default_ledger THEN :default_ledger_id ELSE default_ledger_id END
        WHERE id = :token_id AND user_id = :user_id AND revoked_at IS NULL
    """), params)
    return await get_for_user(db, user_id, token_id)


async def revoke(db: AsyncSession, user_id: int, token_id: int) -> bool:
    result = await execute_dml(db, text("""
        UPDATE api_tokens
        SET revoked_at = COALESCE(revoked_at, UTC_TIMESTAMP(6))
        WHERE id = :token_id AND user_id = :user_id
    """), {"token_id": token_id, "user_id": user_id})
    return bool(result.rowcount)


async def authenticate(db: AsyncSession, token_hash: str) -> AuthenticatedPat | None:
    row = (await db.execute(text("""
        SELECT t.id, t.user_id, t.scopes, t.default_ledger_id
        FROM api_tokens t
        JOIN users u ON u.id = t.user_id
        WHERE t.token_hash = :token_hash
          AND u.deleted_at IS NULL
          AND t.revoked_at IS NULL
          AND (t.expires_at IS NULL OR t.expires_at > UTC_TIMESTAMP(6))
    """), {"token_hash": token_hash})).mappings().one_or_none()
    if row is None:
        return None
    scopes = frozenset(parse_scopes(str(row["scopes"])))
    default_ledger_id = int(row["default_ledger_id"]) if row["default_ledger_id"] is not None else None
    return AuthenticatedPat(
        token_id=int(row["id"]),
        principal=Principal(user_id=int(row["user_id"]), scopes=scopes, source="mcp"),
        default_ledger_id=default_ledger_id,
    )


async def touch_last_used(db: AsyncSession, token_id: int) -> None:
    await db.execute(text("""
        UPDATE api_tokens
        SET last_used_at = UTC_TIMESTAMP(6)
        WHERE id = :token_id
          AND (last_used_at IS NULL OR last_used_at < UTC_TIMESTAMP(6) - INTERVAL 5 MINUTE)
    """), {"token_id": token_id})
