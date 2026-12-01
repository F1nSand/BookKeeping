from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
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
    return UserProfile.model_validate(row)


async def update_profile(db: AsyncSession, user_id: int, update: UserUpdate) -> UserProfile:
    changes = update.model_dump(mode="json", exclude_unset=True)
    if not changes:
        return await get_profile(db, user_id)

    async with db.begin():
        result = await db.execute(
            text("""
                UPDATE users
                SET nickname = COALESCE(:nickname, nickname),
                    avatar_url = COALESCE(:avatar_url, avatar_url),
                    timezone = COALESCE(:timezone, timezone)
                WHERE id = :user_id AND deleted_at IS NULL
                RETURNING id, nickname, avatar_url, timezone, created_at
            """),
            {"user_id": user_id, **dict.fromkeys(("nickname", "avatar_url", "timezone")), **changes},
        )
        row = result.mappings().one_or_none()
        if row is None:
            raise ApiError(401, 40101, "登录账号不可用")
        return UserProfile.model_validate(row)
