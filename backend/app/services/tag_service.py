from collections.abc import Mapping
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.schemas.catalog import Tag, TagCreate, TagCreation, TagUpdate
from app.services.category_service import require_selectable_category

TAG_COLUMNS = "id, name, default_category_id, usage_count, last_used_at"


async def list_tags(
    db: AsyncSession,
    user_id: int,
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
    result = await db.execute(
        text(f"""
            SELECT {TAG_COLUMNS}
            FROM tags
            WHERE user_id = :user_id AND deleted_at IS NULL
              AND strpos(lower(name), lower(:keyword)) > 0
            ORDER BY (default_category_id = :category_id) DESC NULLS LAST,
                     {order}, id
            LIMIT :limit
        """),
        {"user_id": user_id, "category_id": category_id, "keyword": keyword.strip(), "limit": limit},
    )
    return [Tag.model_validate(row) for row in result.mappings()]


async def create_tag(db: AsyncSession, user_id: int, body: TagCreate) -> TagCreation:
    tag = await resolve_tag(db, user_id, body)
    await db.commit()
    return tag


async def resolve_tag(db: AsyncSession, user_id: int, body: TagCreate) -> TagCreation:
    params = {"user_id": user_id, **body.model_dump()}
    while True:
        existing = await db.execute(
            text(f"""
                SELECT {TAG_COLUMNS} FROM tags
                WHERE user_id = :user_id AND deleted_at IS NULL AND lower(name) = lower(:name)
                FOR UPDATE
            """),
            params,
        )
        row = existing.mappings().one_or_none()
        if row is not None:
            return TagCreation(created=False, **row)

        if body.default_category_id is not None:
            await require_selectable_category(db, user_id, body.default_category_id)
        inserted = await db.execute(
            text(f"""
                INSERT INTO tags (user_id, name, default_category_id)
                VALUES (:user_id, :name, :default_category_id)
                ON CONFLICT (user_id, lower(name)) WHERE deleted_at IS NULL DO NOTHING
                RETURNING {TAG_COLUMNS}
            """),
            params,
        )
        row = inserted.mappings().one_or_none()
        if row is not None:
            return TagCreation(created=True, **row)


async def _tag_for_edit(db: AsyncSession, user_id: int, tag_id: int) -> Mapping[str, Any]:
    result = await db.execute(
        text(f"""
            SELECT {TAG_COLUMNS} FROM tags
            WHERE id = :tag_id AND user_id = :user_id AND deleted_at IS NULL
            FOR UPDATE
        """),
        {"tag_id": tag_id, "user_id": user_id},
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise ApiError(404, 40401, "标签不存在")
    return row


async def update_tag(db: AsyncSession, user_id: int, tag_id: int, body: TagUpdate) -> Tag:
    current = await _tag_for_edit(db, user_id, tag_id)
    if not body.model_fields_set:
        return Tag.model_validate(current)
    if body.default_category_id is not None:
        await require_selectable_category(db, user_id, body.default_category_id)
    try:
        result = await db.execute(
            text(f"""
                UPDATE tags
                SET name = COALESCE(:name, name),
                    default_category_id = CASE WHEN :update_category
                        THEN :default_category_id ELSE default_category_id END
                WHERE id = :tag_id AND user_id = :user_id
                RETURNING {TAG_COLUMNS}
            """),
            {
                "tag_id": tag_id,
                "user_id": user_id,
                "update_category": "default_category_id" in body.model_fields_set,
                **body.model_dump(),
            },
        )
    except IntegrityError as error:
        if getattr(error.orig.diag, "constraint_name", None) == "uk_tags_user_name":
            raise ApiError(409, 40901, "标签名称已存在") from error
        raise

    tag = Tag.model_validate(result.mappings().one())
    await db.commit()
    return tag


async def delete_tag(db: AsyncSession, user_id: int, tag_id: int, remove_from_history: bool) -> None:
    await _tag_for_edit(db, user_id, tag_id)
    params = {"tag_id": tag_id, "user_id": user_id}
    if remove_from_history:
        await db.execute(
            text("""
                DELETE FROM expense_tags AS link USING expenses AS expense
                WHERE link.tag_id = :tag_id AND link.expense_id = expense.id
                  AND expense.user_id = :user_id
            """),
            params,
        )
    await db.execute(
        text("UPDATE tags SET deleted_at = NOW() WHERE id = :tag_id AND user_id = :user_id"),
        params,
    )
    await db.commit()
