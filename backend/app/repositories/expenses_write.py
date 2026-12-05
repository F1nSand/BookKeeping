from datetime import date, datetime

from sqlalchemy import bindparam, delete, func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.mysql import execute_dml, insert_unique, utc_datetime
from app.db.tables import expense_tags, expenses
from app.schemas.expense import ExpenseCreate


async def find_request(db: AsyncSession, ledger_id: int, key: str) -> int | None:
    return await db.scalar(select(expenses.c.id).where(
        expenses.c.ledger_id == ledger_id, expenses.c.client_request_id == key,
    ))


async def insert_expense(
    db: AsyncSession, ledger_id: int, actor_id: int, source: str, body: ExpenseCreate,
    category_scope_id: int,
) -> int | None:
    result = await insert_unique(db, insert(expenses).values(
        ledger_id=ledger_id, created_by_user_id=actor_id, source=source,
        category_id=body.category_id, category_scope_id=category_scope_id, amount_cents=body.amount_cents,
        expense_date=body.expense_date, expense_time=utc_datetime(body.expense_time).replace(tzinfo=None),
        note=body.note, client_request_id=str(body.client_request_id),
    ))
    return None if result is None else result.lastrowid


async def find_patch(db: AsyncSession, ledger_id: int, key: str) -> int | None:
    return await db.scalar(text("""
        SELECT expense_id FROM expense_patch_requests WHERE ledger_id = :ledger_id AND client_request_id = :key
    """), {"ledger_id": ledger_id, "key": key})


async def reserve_patch(db: AsyncSession, ledger_id: int, expense_id: int, key: str) -> int | None:
    inserted = await insert_unique(db, text("""
        INSERT INTO expense_patch_requests (ledger_id, client_request_id, expense_id)
        VALUES (:ledger_id, :key, :expense_id)
    """), {"ledger_id": ledger_id, "expense_id": expense_id, "key": key})
    return await find_patch(db, ledger_id, key) if inserted is None else None


async def lock_expense(db: AsyncSession, ledger_id: int, expense_id: int) -> tuple[datetime, int] | None:
    row = (await db.execute(select(expenses.c.expense_time, expenses.c.version).where(
        expenses.c.id == expense_id, expenses.c.ledger_id == ledger_id, expenses.c.deleted_at.is_(None),
    ).with_for_update())).one_or_none()
    return None if row is None else (utc_datetime(row.expense_time), row.version)


async def update_expense(db: AsyncSession, ledger_id: int, expense_id: int, changes: dict[str, int | str | date]) -> None:
    await db.execute(update(expenses).where(
        expenses.c.id == expense_id, expenses.c.ledger_id == ledger_id,
    ).values(**changes, version=expenses.c.version + 1))


async def creator_id(db: AsyncSession, ledger_id: int, expense_id: int) -> int | None:
    return await db.scalar(select(expenses.c.created_by_user_id).where(
        expenses.c.ledger_id == ledger_id, expenses.c.id == expense_id,
    ))


async def delete_expense(db: AsyncSession, ledger_id: int, expense_id: int) -> int | None:
    result = await execute_dml(db, update(expenses).where(
        expenses.c.id == expense_id, expenses.c.ledger_id == ledger_id,
    ).values(
        deleted_at=func.coalesce(expenses.c.deleted_at, func.now(6)),
        version=expenses.c.version + 1,
    ))
    return expense_id if result.rowcount else None


async def restore_expense(db: AsyncSession, ledger_id: int, expense_id: int) -> int | None:
    result = await execute_dml(db, update(expenses).where(
        expenses.c.id == expense_id, expenses.c.ledger_id == ledger_id,
        expenses.c.deleted_at >= func.now(6) - text("INTERVAL 24 HOUR"),
    ).values(deleted_at=None, version=expenses.c.version + 1))
    return expense_id if result.rowcount else None


async def replace_tags(db: AsyncSession, ledger_id: int, expense_id: int, tag_ids: set[int]) -> None:
    params = {"ledger_id": ledger_id, "expense_id": expense_id}
    result = await db.execute(text("""
        SELECT tag_id FROM expense_tags WHERE ledger_id = :ledger_id AND expense_id = :expense_id
    """), params)
    previous = set(result.scalars())
    removed, added = sorted(previous - tag_ids), sorted(tag_ids - previous)
    if removed:
        await db.execute(delete(expense_tags).where(
            expense_tags.c.ledger_id == ledger_id, expense_tags.c.expense_id == expense_id,
            expense_tags.c.tag_id.in_(removed),
        ))
    if added:
        await db.execute(insert(expense_tags), [{**params, "tag_id": tag_id} for tag_id in added])
        await db.execute(text("""
            UPDATE tags SET usage_count = usage_count + 1, last_used_at = NOW(6)
            WHERE ledger_id = :ledger_id AND id IN :ids
        """).bindparams(bindparam("ids", expanding=True)), {**params, "ids": added})
