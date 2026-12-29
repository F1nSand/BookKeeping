from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.schemas.catalog import Category, CategoryCreate, CategoryUpdate

CATEGORY_COLUMNS = "id, name, icon, sort_order, is_system, is_fallback"


async def list_categories(db: AsyncSession, ledger_id: int) -> list[Category]:
    result = await db.execute(
        text(f"""
            SELECT {CATEGORY_COLUMNS}
            FROM categories
            WHERE deleted_at IS NULL AND (is_system OR ledger_id = :ledger_id)
            ORDER BY sort_order, id
        """),
        {"ledger_id": ledger_id},
    )
    return [Category.model_validate(row) for row in result.mappings()]


async def _category_for_edit(
    db: AsyncSession, ledger_id: int, category_id: int, *, lock_row: bool = True
) -> Mapping[str, Any]:
    lock = "FOR UPDATE" if lock_row else ""
    result = await db.execute(
        text(f"""
            SELECT {CATEGORY_COLUMNS}
            FROM categories
            WHERE id = :category_id AND deleted_at IS NULL
              AND (is_system OR ledger_id = :ledger_id)
            {lock}
        """),
        {"category_id": category_id, "ledger_id": ledger_id},
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise ApiError(404, 40401, "分类不存在")
    if row["is_system"]:
        raise ApiError(403, 40301, "系统分类不可修改或删除")
    return dict(row)


async def require_selectable_category(db: AsyncSession, ledger_id: int, category_id: int) -> None:
    result = await db.execute(
        text("""
            SELECT id FROM categories
            WHERE id = :category_id AND deleted_at IS NULL
              AND (is_system OR ledger_id = :ledger_id)
            FOR SHARE
        """),
        {"category_id": category_id, "ledger_id": ledger_id},
    )
    if result.scalar_one_or_none() is None:
        raise ApiError(404, 40401, "分类不存在")


async def _reject_system_name(db: AsyncSession, name: str) -> None:
    result = await db.execute(
        text("""
            SELECT 1 FROM categories
            WHERE is_system AND deleted_at IS NULL AND lower(name) = lower(:name)
        """),
        {"name": name},
    )
    if result.scalar_one_or_none() is not None:
        raise ApiError(409, 40901, "分类名称已存在")


async def create_category(db: AsyncSession, ledger_id: int, body: CategoryCreate) -> Category:
    await _reject_system_name(db, body.name)
    result = await db.execute(
        text(f"""
            INSERT INTO categories (ledger_id, name, icon, sort_order)
            VALUES (:ledger_id, :name, :icon, :sort_order)
            ON CONFLICT (ledger_id, lower(name)) WHERE deleted_at IS NULL DO NOTHING
            RETURNING {CATEGORY_COLUMNS}
        """),
        {"ledger_id": ledger_id, **body.model_dump()},
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise ApiError(409, 40901, "分类名称已存在")
    category = Category.model_validate(row)
    return category


async def update_category(
    db: AsyncSession, ledger_id: int, category_id: int, body: CategoryUpdate
) -> Category:
    current = await _category_for_edit(db, ledger_id, category_id, lock_row=bool(body.model_fields_set))
    if not body.model_fields_set:
        return Category.model_validate(current)
    if body.name is not None:
        await _reject_system_name(db, body.name)
    try:
        result = await db.execute(
            text(f"""
                UPDATE categories
                SET name = COALESCE(:name, name), icon = COALESCE(:icon, icon),
                    sort_order = COALESCE(:sort_order, sort_order)
                WHERE id = :category_id AND ledger_id = :ledger_id
                RETURNING {CATEGORY_COLUMNS}
            """),
            {"category_id": category_id, "ledger_id": ledger_id, **body.model_dump()},
        )
    except IntegrityError as error:
        if (getattr(error.orig, "sqlstate", None) == "23505" and
                getattr(getattr(error.orig, "diag", None), "constraint_name", None) == "uk_categories_ledger_name"):
            raise ApiError(409, 40901, "分类名称已存在") from error
        raise

    category = Category.model_validate(result.mappings().one())
    return category


async def delete_category(
    db: AsyncSession, ledger_id: int, category_id: int, reassign_to_fallback: bool
) -> None:
    await _category_for_edit(db, ledger_id, category_id)
    params = {"category_id": category_id, "ledger_id": ledger_id}
    if reassign_to_fallback:
        fallback = await db.execute(
            text("""
                SELECT id FROM categories
                WHERE is_system AND is_fallback AND deleted_at IS NULL
                FOR SHARE
            """)
        )
        fallback_id = fallback.scalar_one_or_none()
        if fallback_id is None:
            raise ApiError(500, 50000, "系统兜底分类未配置")
        await db.execute(
            text("""
                UPDATE expenses SET category_id = :fallback_id, version = version + 1
                WHERE ledger_id = :ledger_id AND category_id = :category_id
            """),
            {**params, "fallback_id": fallback_id},
        )
    await db.execute(
        text("""
            UPDATE categories SET deleted_at = NOW()
            WHERE id = :category_id AND ledger_id = :ledger_id
        """),
        params,
    )
