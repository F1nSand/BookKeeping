from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.db.mysql import execute_dml, insert_unique, utc_datetime
from app.schemas.user import UserProfile, UserUpdate


async def get_profile(db: AsyncSession, user_id: int) -> UserProfile:
    result = await db.execute(
        text("""
            SELECT id, nickname, avatar_url, timezone, created_at
            FROM users
            WHERE id = :user_id AND deleted_at IS NULL
        """),
        {"user_id": user_id},
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise ApiError(401, 40101, "登录账号不可用")
    return UserProfile.model_validate({**row, "created_at": utc_datetime(row["created_at"])})


async def update_profile(db: AsyncSession, user_id: int, update: UserUpdate) -> UserProfile:
    changes = update.model_dump(mode="json", exclude_unset=True)
    if not changes:
        return await get_profile(db, user_id)

    await db.execute(
        text("""
            UPDATE users
            SET nickname = COALESCE(:nickname, nickname),
                avatar_url = COALESCE(:avatar_url, avatar_url),
                timezone = COALESCE(:timezone, timezone)
            WHERE id = :user_id AND deleted_at IS NULL
        """),
        {"user_id": user_id, **dict.fromkeys(("nickname", "avatar_url", "timezone")), **changes},
    )
    return await get_profile(db, user_id)


async def create_login_user(db: AsyncSession, openid: str, unionid: str | None):
    result = await insert_unique(db, text("""
        INSERT INTO users (wx_openid, wx_unionid) VALUES (:openid, :unionid)
    """), {"openid": openid, "unionid": unionid})
    if result is None:
        return None
    user_id = result.lastrowid
    ledger = await execute_dml(db, text("""
        INSERT INTO ledgers (kind, personal_owner_user_id) VALUES ('personal', :user_id)
    """), {"user_id": user_id})
    await db.execute(text("""
        INSERT INTO ledger_members (ledger_id, user_id, role) VALUES (:ledger_id, :user_id, 'admin')
    """), {"ledger_id": ledger.lastrowid, "user_id": user_id})
    return await active_login_user(db, openid)


async def active_login_user(db: AsyncSession, openid: str):
    result = await db.execute(text("""
        SELECT id, nickname, timezone FROM users WHERE wx_openid = :openid AND deleted_at IS NULL
    """), {"openid": openid})
    return result.mappings().one_or_none()


async def seed_tags(db: AsyncSession, user_id: int) -> None:
    await db.execute(text("""
        INSERT INTO tags (ledger_id, name, default_category_id)
        SELECT l.id, t.name, t.default_category_id
        FROM ledgers l CROSS JOIN system_tag_templates t
        WHERE l.personal_owner_user_id = :user_id ORDER BY t.sort_order, t.id
    """), {"user_id": user_id})
