import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import wraps
from typing import Concatenate

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.principal import LedgerContext, Principal
from app.db.mysql import mysql_errno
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
                cause: BaseException | None = error
                while cause is not None and mysql_errno(cause) not in {1205, 1213}:
                    cause = cause.__cause__ or cause.__context__
                if cause is None or attempt == 2:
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
        await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        yield await authorize(db, principal, ledger_id)
