from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.users import get_profile
from app.repositories.users import update_profile as write_profile
from app.schemas.user import UserProfile, UserUpdate

__all__ = ["get_profile", "update_profile"]


async def update_profile(db: AsyncSession, user_id: int, update: UserUpdate) -> UserProfile:
    async with db.begin():
        return await write_profile(db, user_id, update)
