from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.ledger import LedgerMember, LedgerSummary

SUMMARY = """
    SELECT l.id, l.kind,
           CASE WHEN l.kind = 'personal' THEN coalesce(nullif(l.name, ''), '个人账本') ELSE l.name END AS name,
           CASE WHEN l.kind = 'personal' THEN actor.timezone ELSE l.timezone END AS timezone,
           membership.role,
           (SELECT count(*) FROM ledger_members lm JOIN users u ON u.id = lm.user_id
            WHERE lm.ledger_id = l.id AND lm.left_at IS NULL AND u.deleted_at IS NULL) AS member_count
    FROM ledger_members membership
    JOIN ledgers l ON l.id = membership.ledger_id
    JOIN users actor ON actor.id = membership.user_id
    WHERE membership.user_id = :actor AND membership.left_at IS NULL AND actor.deleted_at IS NULL
      AND (l.kind = 'shared' OR l.personal_owner_user_id = :actor)
"""


async def list_ledgers(db: AsyncSession, actor: int) -> list[LedgerSummary]:
    rows = await db.execute(text(SUMMARY + " ORDER BY (l.kind = 'personal') DESC, l.id"), {"actor": actor})
    return [LedgerSummary.model_validate(row) for row in rows.mappings()]


async def summary(db: AsyncSession, actor: int, ledger_id: int) -> LedgerSummary:
    rows = await db.execute(text(SUMMARY + " AND l.id = :ledger_id"), {"actor": actor, "ledger_id": ledger_id})
    return LedgerSummary.model_validate(rows.mappings().one())


async def create(db: AsyncSession, actor: int, name: str, timezone: str) -> int:
    ledger_id = (await db.execute(text("""
        INSERT INTO ledgers(kind, name, timezone) VALUES ('shared', :name, :timezone) RETURNING id
    """), {"name": name, "timezone": timezone})).scalar_one()
    await db.execute(text("""
        INSERT INTO ledger_members (ledger_id, user_id, role) VALUES (:id, :actor, 'admin')
    """), {"id": ledger_id, "actor": actor})
    await db.execute(text("INSERT INTO ledger_roster_locks (ledger_id) VALUES (:id)"), {"id": ledger_id})
    return ledger_id


async def update(db: AsyncSession, ledger_id: int, name: str | None, timezone: str | None) -> None:
    await db.execute(text("""
        UPDATE ledgers SET name = coalesce(:name, name), timezone = coalesce(:timezone, timezone)
        WHERE id = :id
    """), {"id": ledger_id, "name": name, "timezone": timezone})


async def lock(db: AsyncSession, ledger_id: int) -> None:
    # This lock serializes roster changes and stays compatible with expense foreign-key checks.
    await db.execute(text("""
        SELECT ledger_id FROM ledger_roster_locks WHERE ledger_id = :id FOR UPDATE
    """), {"id": ledger_id})


async def members(db: AsyncSession, ledger_id: int, actor: int) -> list[LedgerMember]:
    rows = await db.execute(text("""
        SELECT u.id AS user_id, u.nickname, m.role, u.id = :actor AS is_self
        FROM ledger_members m JOIN users u ON u.id = m.user_id
        WHERE m.ledger_id = :id AND m.left_at IS NULL AND u.deleted_at IS NULL
        ORDER BY (m.role = 'admin') DESC, u.id
    """), {"id": ledger_id, "actor": actor})
    return [LedgerMember.model_validate(row) for row in rows.mappings()]


async def set_role(db: AsyncSession, ledger_id: int, user_id: int, role: str) -> None:
    await db.execute(text("""
        UPDATE ledger_members SET role = :role WHERE ledger_id = :id AND user_id = :user_id
    """), {"id": ledger_id, "user_id": user_id, "role": role})


async def create_invite(
    db: AsyncSession, ledger_id: int, actor: int, code: str, hours: int, max_uses: int | None,
):
    return (await db.execute(text("""
        INSERT INTO ledger_invites (ledger_id, created_by_user_id, code, expires_at, max_uses)
        VALUES (:id, :actor, :code, clock_timestamp() + :hours * interval '1 hour', :max_uses)
        ON CONFLICT (code) DO NOTHING RETURNING code, expires_at, max_uses, used_count
    """), {"id": ledger_id, "actor": actor, "code": code, "hours": hours, "max_uses": max_uses}
    )).mappings().one_or_none()


async def invite_ledger(db: AsyncSession, code: str) -> int | None:
    return await db.scalar(text("SELECT ledger_id FROM ledger_invites WHERE code = :code"), {"code": code})


async def invite(db: AsyncSession, code: str, actor: int, *, joining: bool = False):
    lock_clause = " FOR UPDATE OF i" if joining else ""
    return (await db.execute(text("""
        SELECT i.id, i.ledger_id, l.name AS ledger_name, u.nickname AS inviter_nickname, i.expires_at,
               i.expires_at <= clock_timestamp() OR i.revoked_at IS NOT NULL AS inactive,
               i.max_uses IS NOT NULL AND i.used_count >= i.max_uses AS exhausted,
               EXISTS (SELECT 1 FROM ledger_members m WHERE m.ledger_id = l.id
                       AND m.user_id = :actor AND m.left_at IS NULL) AS already_member,
               (SELECT count(*) FROM ledger_members lm JOIN users member ON member.id = lm.user_id
                WHERE lm.ledger_id = l.id AND lm.left_at IS NULL AND member.deleted_at IS NULL) AS member_count
        FROM ledger_invites i JOIN ledgers l ON l.id = i.ledger_id JOIN users u ON u.id = i.created_by_user_id
        WHERE i.code = :code AND l.kind = 'shared'
    """ + lock_clause), {"code": code, "actor": actor})).mappings().one_or_none()


async def join(db: AsyncSession, ledger_id: int, actor: int, invite_id: int) -> None:
    await db.execute(text("""
        INSERT INTO ledger_members (ledger_id, user_id, role) VALUES (:id, :actor, 'member')
        ON CONFLICT (ledger_id, user_id) DO UPDATE SET left_at = NULL, role = 'member'
    """), {"id": ledger_id, "actor": actor})
    await db.execute(text("UPDATE ledger_invites SET used_count = used_count + 1 WHERE id = :id"), {"id": invite_id})


async def revoke_invites(db: AsyncSession, ledger_id: int, creator: int | None = None) -> None:
    await db.execute(text("""
        UPDATE ledger_invites SET revoked_at = now()
        WHERE ledger_id = :id AND revoked_at IS NULL
          AND (CAST(:creator AS bigint) IS NULL OR created_by_user_id = :creator)
    """), {"id": ledger_id, "creator": creator})
