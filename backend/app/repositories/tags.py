from collections.abc import Mapping
from typing import Any, Literal

from sqlalchemy import bindparam, text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.db.mysql import insert_unique, mysql_errno, utc_datetime
from app.repositories.categories import require_selectable_category
from app.schemas.catalog import Tag, TagCreate, TagCreation, TagUpdate

TAG_COLUMNS = "id, name, default_category_id, usage_count, last_used_at"


def _tag_values(row: RowMapping) -> dict[str, Any]:
    values = dict(row)
    if values["last_used_at"] is not None:
        values["last_used_at"] = utc_datetime(values["last_used_at"])
    return values


async def list_tags(
    db: AsyncSession,
    ledger_id: int,
    sort: Literal["recent", "frequent"],
    category_id: int | None,
    keyword: str,
    limit: int,
) -> list[Tag]:
    order = (
        "last_used_at DESC, usage_count DESC"
        if sort == "recent"
        else "usage_count DESC, last_used_at DESC"
    )
    keyword = keyword.strip()
    search = "AND LOCATE(LOWER(:keyword), LOWER(name)) > 0" if keyword else ""
    result = await db.execute(
        text(f"""
            SELECT {TAG_COLUMNS}
            FROM tags
            WHERE ledger_id = :ledger_id AND deleted_at IS NULL
              {search}
            ORDER BY (default_category_id = :category_id) DESC,
                     {order}, id
            LIMIT :limit
        """),
        {"ledger_id": ledger_id, "category_id": category_id, "keyword": keyword.strip(), "limit": limit},
    )
    return [Tag.model_validate(_tag_values(row)) for row in result.mappings()]


async def create_tag(db: AsyncSession, ledger_id: int, body: TagCreate) -> TagCreation:
    tag = await resolve_tag(db, ledger_id, body)
    return tag


async def resolve_tag(db: AsyncSession, ledger_id: int, body: TagCreate) -> TagCreation:
    params = {"ledger_id": ledger_id, **body.model_dump()}
    for _ in range(3):
        existing = await db.execute(
            text(f"""
                SELECT {TAG_COLUMNS} FROM tags
                WHERE ledger_id = :ledger_id AND active_name = lower(:name)
                FOR UPDATE
            """),
            params,
        )
        row = existing.mappings().one_or_none()
        if row is not None:
            return TagCreation(created=False, **_tag_values(row))

        scope = 0
        if body.default_category_id is not None:
            scope = await require_selectable_category(db, ledger_id, body.default_category_id)
        inserted = await insert_unique(db, text("""
            INSERT INTO tags (ledger_id, name, default_category_id, category_scope_id)
            VALUES (:ledger_id, :name, :default_category_id, :scope)
        """), {**params, "scope": scope})
        if inserted is not None:
            values = await _tag_for_edit(db, ledger_id, inserted.lastrowid, lock_row=False)
            return TagCreation(created=True, **values)

    raise ApiError(500, 50000, "标签正在变更，请重试")


async def _tag_for_edit(db: AsyncSession, ledger_id: int, tag_id: int, *, lock_row: bool = True) -> Mapping[str, Any]:
    lock = "FOR UPDATE" if lock_row else ""
    result = await db.execute(
        text(f"""
            SELECT {TAG_COLUMNS} FROM tags
            WHERE id = :tag_id AND ledger_id = :ledger_id AND deleted_at IS NULL
            {lock}
        """),
        {"tag_id": tag_id, "ledger_id": ledger_id},
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise ApiError(404, 40401, "标签不存在")
    return _tag_values(row)


async def update_tag(db: AsyncSession, ledger_id: int, tag_id: int, body: TagUpdate) -> Tag:
    current = await _tag_for_edit(db, ledger_id, tag_id, lock_row=bool(body.model_fields_set))
    if not body.model_fields_set:
        return Tag.model_validate(current)
    scope = 0
    if body.default_category_id is not None:
        scope = await require_selectable_category(db, ledger_id, body.default_category_id)
    try:
        await db.execute(
            text("""
                UPDATE tags
                SET name = COALESCE(:name, name),
                    default_category_id = CASE WHEN :update_category
                        THEN :default_category_id ELSE default_category_id END,
                    category_scope_id = CASE WHEN :update_category THEN :scope ELSE category_scope_id END
                WHERE id = :tag_id AND ledger_id = :ledger_id
            """),
            {
                "scope": scope,
                "tag_id": tag_id,
                "ledger_id": ledger_id,
                "update_category": "default_category_id" in body.model_fields_set,
                **body.model_dump(),
            },
        )
    except IntegrityError as error:
        if mysql_errno(error) == 1062:
            raise ApiError(409, 40901, "标签名称已存在") from error
        raise

    return Tag.model_validate(await _tag_for_edit(db, ledger_id, tag_id, lock_row=False))


async def delete_tag(db: AsyncSession, ledger_id: int, tag_id: int, remove_from_history: bool) -> None:
    await _tag_for_edit(db, ledger_id, tag_id)
    params = {"tag_id": tag_id, "ledger_id": ledger_id}
    if remove_from_history:
        await db.execute(
            text("""
                DELETE FROM expense_tags WHERE ledger_id = :ledger_id AND tag_id = :tag_id
            """),
            params,
        )
    await db.execute(
        text("UPDATE tags SET deleted_at = NOW(6) WHERE id = :tag_id AND ledger_id = :ledger_id"),
        params,
    )

async def lock_active_ids(db: AsyncSession, ledger_id: int, ids: set[int]) -> set[int]:
    result = await db.execute(text("""
        SELECT id FROM tags WHERE ledger_id = :ledger_id AND deleted_at IS NULL AND id IN :ids
        ORDER BY id FOR UPDATE
    """).bindparams(bindparam("ids", expanding=True)), {"ledger_id": ledger_id, "ids": sorted(ids)})
    return set(result.scalars())
