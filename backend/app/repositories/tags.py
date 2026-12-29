from collections.abc import Mapping
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.repositories.categories import require_selectable_category
from app.schemas.catalog import Tag, TagCreate, TagCreation, TagUpdate

TAG_COLUMNS = "id, name, default_category_id, usage_count, last_used_at"


async def list_tags(
    db: AsyncSession,
    ledger_id: int,
    sort: Literal["recent", "frequent"],
    category_id: int | None,
    keyword: str,
    limit: int,
) -> list[Tag]:
    order = (
        "last_used_at DESC NULLS LAST, usage_count DESC"
        if sort == "recent"
        else "usage_count DESC, last_used_at DESC NULLS LAST"
    )
    keyword = keyword.strip()
    search = "AND strpos(lower(name), lower(:keyword)) > 0" if keyword else ""
    result = await db.execute(
        text(f"""
            SELECT {TAG_COLUMNS}
            FROM tags
            WHERE ledger_id = :ledger_id AND deleted_at IS NULL
              {search}
            ORDER BY (default_category_id = :category_id) DESC NULLS LAST,
                     {order}, id
            LIMIT :limit
        """),
        {"ledger_id": ledger_id, "category_id": category_id, "keyword": keyword.strip(), "limit": limit},
    )
    return [Tag.model_validate(row) for row in result.mappings()]


async def create_tag(db: AsyncSession, ledger_id: int, body: TagCreate) -> TagCreation:
    tag = await resolve_tag(db, ledger_id, body)
    return tag


async def resolve_tag(db: AsyncSession, ledger_id: int, body: TagCreate) -> TagCreation:
    params = {"ledger_id": ledger_id, **body.model_dump()}
    for _ in range(3):
        existing = await db.execute(
            text(f"""
                SELECT {TAG_COLUMNS} FROM tags
                WHERE ledger_id = :ledger_id AND deleted_at IS NULL AND lower(name) = lower(:name)
                FOR UPDATE
            """),
            params,
        )
        row = existing.mappings().one_or_none()
        if row is not None:
            return TagCreation(created=False, **row)

        if body.default_category_id is not None:
            await require_selectable_category(db, ledger_id, body.default_category_id)
        inserted = await db.execute(
            text(f"""
                INSERT INTO tags (ledger_id, name, default_category_id)
                VALUES (:ledger_id, :name, :default_category_id)
                ON CONFLICT (ledger_id, lower(name)) WHERE deleted_at IS NULL DO NOTHING
                RETURNING {TAG_COLUMNS}
            """),
            params,
        )
        row = inserted.mappings().one_or_none()
        if row is not None:
            return TagCreation(created=True, **row)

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
    return dict(row)


async def update_tag(db: AsyncSession, ledger_id: int, tag_id: int, body: TagUpdate) -> Tag:
    current = await _tag_for_edit(db, ledger_id, tag_id, lock_row=bool(body.model_fields_set))
    if not body.model_fields_set:
        return Tag.model_validate(current)
    if body.default_category_id is not None:
        await require_selectable_category(db, ledger_id, body.default_category_id)
    try:
        result = await db.execute(
            text(f"""
                UPDATE tags
                SET name = COALESCE(:name, name),
                    default_category_id = CASE WHEN :update_category
                        THEN :default_category_id ELSE default_category_id END
                WHERE id = :tag_id AND ledger_id = :ledger_id
                RETURNING {TAG_COLUMNS}
            """),
            {
                "tag_id": tag_id,
                "ledger_id": ledger_id,
                "update_category": "default_category_id" in body.model_fields_set,
                **body.model_dump(),
            },
        )
    except IntegrityError as error:
        if (getattr(error.orig, "sqlstate", None) == "23505" and
                getattr(getattr(error.orig, "diag", None), "constraint_name", None) == "uk_tags_ledger_name"):
            raise ApiError(409, 40901, "标签名称已存在") from error
        raise

    tag = Tag.model_validate(result.mappings().one())
    return tag


async def delete_tag(db: AsyncSession, ledger_id: int, tag_id: int, remove_from_history: bool) -> None:
    await _tag_for_edit(db, ledger_id, tag_id)
    params = {"tag_id": tag_id, "ledger_id": ledger_id}
    if remove_from_history:
        await db.execute(
            text("""
                DELETE FROM expense_tags AS link USING expenses AS expense
                WHERE link.tag_id = :tag_id AND link.expense_id = expense.id
                  AND expense.ledger_id = :ledger_id
            """),
            params,
        )
    await db.execute(
        text("UPDATE tags SET deleted_at = NOW() WHERE id = :tag_id AND ledger_id = :ledger_id"),
        params,
    )

async def lock_active_ids(db: AsyncSession, ledger_id: int, ids: set[int]) -> set[int]:
    result = await db.execute(text("""
        SELECT id FROM tags WHERE ledger_id = :ledger_id AND deleted_at IS NULL AND id = ANY(:ids)
        ORDER BY id FOR NO KEY UPDATE
    """), {"ledger_id": ledger_id, "ids": sorted(ids)})
    return set(result.scalars())
