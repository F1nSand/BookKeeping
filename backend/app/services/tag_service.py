from sqlalchemy.ext.asyncio import AsyncSession

from app.core.principal import LedgerContext
from app.db.uow import ledger_write
from app.repositories import tags
from app.schemas.catalog import Tag, TagCreate, TagCreation, TagUpdate
from app.services.category_service import require_catalog_admin


@ledger_write
async def create_tag(db: AsyncSession, ledger: LedgerContext, body: TagCreate) -> TagCreation:
    require_catalog_admin(ledger)
    return await tags.create_tag(db, ledger.id, body)


@ledger_write
async def update_tag(db: AsyncSession, ledger: LedgerContext, tag_id: int, body: TagUpdate) -> Tag:
    require_catalog_admin(ledger)
    return await tags.update_tag(db, ledger.id, tag_id, body)


@ledger_write
async def delete_tag(db: AsyncSession, ledger: LedgerContext, tag_id: int, remove_from_history: bool) -> None:
    require_catalog_admin(ledger)
    await tags.delete_tag(db, ledger.id, tag_id, remove_from_history)
