from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Executable


def utc_datetime(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def mysql_errno(error: BaseException) -> int | None:
    args = getattr(getattr(error, "orig", error), "args", ())
    return args[0] if args and isinstance(args[0], int) else None


async def execute_dml(
    db: AsyncSession, statement: Executable, params: dict[str, Any] | None = None,
) -> CursorResult[Any]:
    return cast(CursorResult[Any], await db.execute(statement, params))


async def insert_unique(
    db: AsyncSession, statement: Executable, params: dict[str, Any] | None = None,
) -> CursorResult[Any] | None:
    # Unlike INSERT IGNORE, this only handles duplicate keys and leaves other violations visible.
    try:
        async with db.begin_nested():
            return await execute_dml(db, statement, params)
    except IntegrityError as error:
        if mysql_errno(error) != 1062:
            raise
        return None
