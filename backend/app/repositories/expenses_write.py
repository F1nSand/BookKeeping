from datetime import date, datetime

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tables import expenses
from app.schemas.expense import ExpenseCreate


async def find_request(db: AsyncSession, ledger_id: int, key: str) -> int | None:
    return await db.scalar(select(expenses.c.id).where(
        expenses.c.ledger_id == ledger_id, expenses.c.client_request_id == key,
    ))


async def insert_expense(
    db: AsyncSession, ledger_id: int, actor_id: int, source: str, body: ExpenseCreate,
) -> int | None:
    return await db.scalar(insert(expenses).values(
        ledger_id=ledger_id, created_by_user_id=actor_id, source=source,
        category_id=body.category_id, amount_cents=body.amount_cents,
        expense_date=body.expense_date, expense_time=body.expense_time,
        note=body.note, client_request_id=str(body.client_request_id),
    ).on_conflict_do_nothing(index_elements=["ledger_id", "client_request_id"]).returning(expenses.c.id))


async def find_patch(db: AsyncSession, ledger_id: int, key: str) -> int | None:
    return await db.scalar(text("""
        SELECT expense_id FROM expense_patch_requests WHERE ledger_id = :ledger_id AND client_request_id = :key
    """), {"ledger_id": ledger_id, "key": key})


async def reserve_patch(db: AsyncSession, ledger_id: int, expense_id: int, key: str) -> int | None:
    params = {"ledger_id": ledger_id, "expense_id": expense_id, "key": key}
    inserted = await db.scalar(text("""
        INSERT INTO expense_patch_requests (ledger_id, client_request_id, expense_id)
        SELECT ledger_id, :key, id FROM expenses
        WHERE ledger_id = :ledger_id AND id = :expense_id
        ON CONFLICT (ledger_id, client_request_id) DO NOTHING RETURNING expense_id
    """), params)
    if inserted is not None:
        return None
    return await find_patch(db, ledger_id, key)


async def lock_expense(db: AsyncSession, ledger_id: int, expense_id: int) -> tuple[datetime, int] | None:
    row = (await db.execute(select(expenses.c.expense_time, expenses.c.version).where(
        expenses.c.id == expense_id, expenses.c.ledger_id == ledger_id, expenses.c.deleted_at.is_(None),
    ).with_for_update(key_share=True))).one_or_none()
    return None if row is None else (row.expense_time, row.version)


async def update_expense(db: AsyncSession, ledger_id: int, expense_id: int, changes: dict[str, int | str | date]) -> None:
    await db.execute(update(expenses).where(
        expenses.c.id == expense_id, expenses.c.ledger_id == ledger_id,
    ).values(**changes, version=expenses.c.version + 1))


async def creator_id(db: AsyncSession, ledger_id: int, expense_id: int) -> int | None:
    return await db.scalar(select(expenses.c.created_by_user_id).where(
        expenses.c.ledger_id == ledger_id, expenses.c.id == expense_id,
    ))


async def delete_expense(db: AsyncSession, ledger_id: int, expense_id: int) -> int | None:
    return await db.scalar(update(expenses).where(
        expenses.c.id == expense_id, expenses.c.ledger_id == ledger_id,
    ).values(
        deleted_at=func.coalesce(expenses.c.deleted_at, func.now()),
        version=expenses.c.version + 1,
    ).returning(expenses.c.id))


async def restore_expense(db: AsyncSession, ledger_id: int, expense_id: int) -> int | None:
    return await db.scalar(update(expenses).where(
        expenses.c.id == expense_id, expenses.c.ledger_id == ledger_id,
        expenses.c.deleted_at >= func.now() - text("INTERVAL '24 hours'"),
    ).values(deleted_at=None, version=expenses.c.version + 1).returning(expenses.c.id))


async def replace_tags(db: AsyncSession, ledger_id: int, expense_id: int, tag_ids: set[int]) -> None:
    params = {"ledger_id": ledger_id, "expense_id": expense_id}
    result = await db.execute(text("""
        SELECT tag_id FROM expense_tags WHERE ledger_id = :ledger_id AND expense_id = :expense_id
    """), params)
    previous = set(result.scalars())
    removed, added = sorted(previous - tag_ids), sorted(tag_ids - previous)
    if removed:
        await db.execute(text("""
            DELETE FROM expense_tags WHERE ledger_id = :ledger_id AND expense_id = :expense_id AND tag_id = ANY(:ids)
        """), {**params, "ids": removed})
    if added:
        await db.execute(text("""
            INSERT INTO expense_tags (ledger_id, expense_id, tag_id)
            SELECT :ledger_id, :expense_id, unnest(CAST(:ids AS bigint[]))
        """), {**params, "ids": added})
        await db.execute(text("""
            UPDATE tags SET usage_count = usage_count + 1, last_used_at = NOW()
            WHERE ledger_id = :ledger_id AND id = ANY(:ids)
        """), {**params, "ids": added})
