import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import wraps
from typing import Concatenate

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.principal import LedgerContext, Principal
from app.repositories.ledgers import authorize


def ledger_write[**P, T](
    operation: Callable[Concatenate[AsyncSession, LedgerContext, P], Awaitable[T]],
) -> Callable[Concatenate[AsyncSession, Principal, int | None, P], Awaitable[T]]:
    @wraps(operation)
    async def execute(
        db: AsyncSession, principal: Principal, ledger_id: int | None, /,
        *args: P.args, **kwargs: P.kwargs,
    ) -> T:
        for attempt in range(3):
            try:
                async with db.begin():
                    ledger = await authorize(db, principal, ledger_id, write=True)
                    return await operation(db, ledger, *args, **kwargs)
            except DBAPIError as error:
                if getattr(error.orig, "sqlstate", None) not in {"40P01", "40001"} or attempt == 2:
                    raise
                await asyncio.sleep(0.01 * (attempt + 1))
        raise AssertionError("transaction retry loop exhausted")
    return execute


@asynccontextmanager
async def ledger_read(
    db: AsyncSession, principal: Principal, ledger_id: int | None = None,
) -> AsyncIterator[LedgerContext]:
    async with db.begin():
        # Membership and data use one snapshot, including multi-query responses.
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        yield await authorize(db, principal, ledger_id)
