from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.core.principal import LedgerContext, Principal


async def authorize(
    db: AsyncSession, principal: Principal, ledger_id: int | None = None, *, write: bool = False,
    admin: bool = False,
) -> LedgerContext:
    if ("write" if write else "read") not in principal.scopes:
        raise ApiError(403, 40301, "账本权限不足")
    lock = " FOR SHARE OF u, m" if write else ""
    target = "l.personal_owner_user_id = :user_id" if ledger_id is None else "l.id = :ledger_id"
    row = (await db.execute(text(f"""
        SELECT l.id, l.kind, m.role,
               CASE WHEN l.kind = 'personal' THEN u.timezone ELSE l.timezone END AS timezone
        FROM users u JOIN ledger_members m ON m.user_id = u.id
        JOIN ledgers l ON l.id = m.ledger_id
        WHERE u.id = :user_id AND u.deleted_at IS NULL AND m.left_at IS NULL
          AND (l.kind = 'shared' OR l.personal_owner_user_id = u.id) AND {target}{lock}
    """), {"user_id": principal.user_id, "ledger_id": ledger_id})).mappings().one_or_none()
    if row is None:
        if ledger_id is None:
            raise ApiError(401, 40101, "登录账号不可用")
        await require_active_user(db, principal.user_id)
        raise ApiError(403, 40302, "你已不在该共享账本中")
    if admin and row["role"] != "admin":
        raise ApiError(403, 40301, "仅管理员可执行此操作")
    return LedgerContext(row["id"], principal, row["timezone"], row["kind"] == "shared", row["role"])


async def leave(db: AsyncSession, ledger_id: int, user_id: int) -> None:
    await db.execute(text("""
        UPDATE ledger_members m SET left_at = now()
        FROM ledgers l WHERE l.id = m.ledger_id AND l.kind = 'shared'
          AND m.ledger_id = :ledger_id AND m.user_id = :user_id AND m.left_at IS NULL
    """), {"ledger_id": ledger_id, "user_id": user_id})


async def require_active_user(db: AsyncSession, user_id: int, *, write: bool = False) -> None:
    lock = " FOR SHARE" if write else ""
    user = await db.scalar(text("SELECT id FROM users WHERE id = :id AND deleted_at IS NULL" + lock), {"id": user_id})
    if user is None:
        raise ApiError(401, 40101, "登录账号不可用")
