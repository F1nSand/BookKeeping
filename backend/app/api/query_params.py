from typing import Annotated

from fastapi import Query

from app.core.exceptions import ApiError

IdQuery = Annotated[str, Query(max_length=2000)]


def parse_ids(value: str) -> list[int]:
    if not value.strip():
        return []
    parts = [part.strip() for part in value.split(",")]
    try:
        ids = [int(part) for part in parts if part.isascii() and part.isdecimal()]
    except ValueError as error:
        raise ApiError(400, 40001, "筛选 ID 无效") from error
    if len(ids) != len(parts) or any(not 0 < item <= 2**63 - 1 for item in ids):
        raise ApiError(400, 40001, "筛选 ID 无效")
    return sorted(set(ids))
