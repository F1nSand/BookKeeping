from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.core.principal import LedgerContext
from app.db.uow import ledger_write
from app.repositories import categories
from app.schemas.catalog import Category, CategoryCreate, CategoryUpdate


def require_catalog_admin(ledger: LedgerContext) -> None:
    if ledger.shared and ledger.role != "admin":
        raise ApiError(403, 40301, "账本权限不足")


@ledger_write
async def create_category(db: AsyncSession, ledger: LedgerContext, body: CategoryCreate) -> Category:
    require_catalog_admin(ledger)
    return await categories.create_category(db, ledger.id, body)


@ledger_write
async def update_category(db: AsyncSession, ledger: LedgerContext, category_id: int, body: CategoryUpdate) -> Category:
    require_catalog_admin(ledger)
    return await categories.update_category(db, ledger.id, category_id, body)


@ledger_write
async def delete_category(db: AsyncSession, ledger: LedgerContext, category_id: int, reassign_to_fallback: bool) -> None:
    require_catalog_admin(ledger)
    await categories.delete_category(db, ledger.id, category_id, reassign_to_fallback)
