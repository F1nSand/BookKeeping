from datetime import date, datetime
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.schemas.catalog import TagCreate
from app.schemas.expense import BatchRequest, BatchResult, Expense, ExpenseCreate, ExpenseUpdate
from app.schemas.user import UserProfile
from app.services.category_service import require_selectable_category
from app.services.expense_queries import get_expense
from app.services.tag_service import resolve_tag


async def _lock_writer(db: AsyncSession, user_id: int) -> None:
    result = await db.execute(
        text("SELECT id FROM users WHERE id = :user_id AND deleted_at IS NULL FOR NO KEY UPDATE"),
        {"user_id": user_id},
    )
    if result.scalar_one_or_none() is None:
        raise ApiError(401, 40101, "登录账号不可用")


def _local_date(day: date | None, moment: datetime, timezone: str) -> date:
    actual = moment.astimezone(ZoneInfo(timezone)).date()
    if day is not None and day != actual:
        raise ApiError(400, 40001, "账单日期和发生时间不一致")
    return actual


async def _resolve_tags(db: AsyncSession, user_id: int, ids: list[int], names: list[str]) -> set[int]:
    tag_ids = set(ids)
    if tag_ids:
        result = await db.execute(
            text("""
                SELECT id FROM tags
                WHERE user_id = :user_id AND deleted_at IS NULL AND id = ANY(:ids)
                ORDER BY id FOR UPDATE
            """),
            {"user_id": user_id, "ids": sorted(tag_ids)},
        )
        if set(result.scalars()) != tag_ids:
            raise ApiError(400, 40001, "标签不存在或已删除")
    if len(tag_ids) > 5:
        raise ApiError(400, 40001, "每笔账单最多关联 5 个标签")

    for name in sorted(set(names), key=str.lower):
        tag = await resolve_tag(db, user_id, TagCreate(name=name))
        tag_ids.add(tag.id)
        if len(tag_ids) > 5:
            raise ApiError(400, 40001, "每笔账单最多关联 5 个标签")
    return tag_ids


async def _replace_tags(db: AsyncSession, expense_id: int, tag_ids: set[int]) -> None:
    result = await db.execute(
        text("SELECT tag_id FROM expense_tags WHERE expense_id = :expense_id"),
        {"expense_id": expense_id},
    )
    previous = set(result.scalars())
    removed = sorted(previous - tag_ids)
    added = sorted(tag_ids - previous)
    if removed:
        await db.execute(
            text("DELETE FROM expense_tags WHERE expense_id = :expense_id AND tag_id = ANY(:ids)"),
            {"expense_id": expense_id, "ids": removed},
        )
    if added:
        await db.execute(
            text("INSERT INTO expense_tags (expense_id, tag_id) SELECT :expense_id, unnest(CAST(:ids AS bigint[]))"),
            {"expense_id": expense_id, "ids": added},
        )
        await db.execute(
            text("UPDATE tags SET usage_count = usage_count + 1, last_used_at = NOW() WHERE id = ANY(:ids)"),
            {"ids": added},
        )


async def create_expense(db: AsyncSession, user: UserProfile, body: ExpenseCreate) -> Expense:
    await _lock_writer(db, user.id)
    params = {
        "user_id": user.id,
        **body.model_dump(exclude={"tag_ids", "tag_names"}),
        "client_request_id": str(body.client_request_id),
    }
    result = await db.execute(
        text("SELECT id FROM expenses WHERE user_id = :user_id AND client_request_id = :client_request_id"),
        params,
    )
    expense_id = result.scalar_one_or_none()
    if expense_id is None:
        _local_date(body.expense_date, body.expense_time, user.timezone)
        await require_selectable_category(db, user.id, body.category_id)
        tags = await _resolve_tags(db, user.id, body.tag_ids, body.tag_names)
        result = await db.execute(
            text("""
                INSERT INTO expenses (user_id, category_id, amount_cents, expense_date, expense_time, note, client_request_id)
                VALUES (:user_id, :category_id, :amount_cents, :expense_date, :expense_time, :note, :client_request_id)
                RETURNING id
            """),
            params,
        )
        expense_id = result.scalar_one()
        await _replace_tags(db, expense_id, tags)

    expense = await get_expense(db, user, expense_id)
    await db.commit()
    return expense


async def update_expense(
    db: AsyncSession, user: UserProfile, expense_id: int, body: ExpenseUpdate
) -> Expense:
    await _lock_writer(db, user.id)
    params = {"user_id": user.id, "expense_id": expense_id}
    if body.client_request_id is not None:
        params["request_id"] = str(body.client_request_id)
        result = await db.execute(
            text("""
                SELECT expense_id FROM expense_patch_requests
                WHERE user_id = :user_id AND client_request_id = :request_id
            """),
            params,
        )
        prior_id = result.scalar_one_or_none()
        if prior_id is not None:
            if prior_id != expense_id:
                raise ApiError(409, 40901, "该请求编号已用于另一笔账单")
            expense = await get_expense(db, user, expense_id)
            await db.commit()
            return expense

    if body.category_id is not None:
        await require_selectable_category(db, user.id, body.category_id)

    result = await db.execute(
        text("""
            SELECT expense_time FROM expenses
            WHERE id = :expense_id AND user_id = :user_id AND deleted_at IS NULL
            FOR UPDATE
        """),
        params,
    )
    current_time = result.scalar_one_or_none()
    if current_time is None:
        raise ApiError(404, 40401, "账单不存在")

    expense_time = body.expense_time
    if expense_time is None and body.expense_date is not None:
        local = current_time.astimezone(ZoneInfo(user.timezone))
        expense_time = datetime.combine(body.expense_date, local.timetz())
    expense_date = _local_date(body.expense_date, expense_time, user.timezone) if expense_time else None
    if any(value is not None for value in (body.amount_cents, body.category_id, expense_time, body.note)):
        await db.execute(
            text("""
                UPDATE expenses
                SET amount_cents = COALESCE(:amount_cents, amount_cents),
                    category_id = COALESCE(:category_id, category_id),
                    expense_date = COALESCE(:expense_date, expense_date),
                    expense_time = COALESCE(:expense_time, expense_time),
                    note = COALESCE(:note, note)
                WHERE id = :expense_id AND user_id = :user_id
            """),
            {
                **params, "amount_cents": body.amount_cents, "category_id": body.category_id,
                "expense_date": expense_date, "expense_time": expense_time, "note": body.note,
            },
        )
    if body.tag_ids is not None or body.tag_names is not None:
        tags = await _resolve_tags(db, user.id, body.tag_ids or [], body.tag_names or [])
        await _replace_tags(db, expense_id, tags)
    if body.client_request_id is not None:
        await db.execute(
            text("""
                INSERT INTO expense_patch_requests (user_id, client_request_id, expense_id)
                VALUES (:user_id, :request_id, :expense_id)
            """),
            params,
        )

    expense = await get_expense(db, user, expense_id)
    await db.commit()
    return expense


async def delete_expense(db: AsyncSession, user_id: int, expense_id: int) -> None:
    await _lock_writer(db, user_id)
    result = await db.execute(
        text("""
            UPDATE expenses SET deleted_at = COALESCE(deleted_at, NOW())
            WHERE id = :expense_id AND user_id = :user_id RETURNING id
        """),
        {"expense_id": expense_id, "user_id": user_id},
    )
    if result.scalar_one_or_none() is None:
        raise ApiError(404, 40401, "账单不存在")
    await db.commit()


async def restore_expense(db: AsyncSession, user: UserProfile, expense_id: int) -> Expense:
    await _lock_writer(db, user.id)
    result = await db.execute(
        text("""
            UPDATE expenses SET deleted_at = NULL
            WHERE id = :expense_id AND user_id = :user_id
              AND deleted_at >= NOW() - INTERVAL '24 hours'
            RETURNING id
        """),
        {"expense_id": expense_id, "user_id": user.id},
    )
    if result.scalar_one_or_none() is None:
        raise ApiError(404, 40401, "没有可恢复的账单")
    expense = await get_expense(db, user, expense_id)
    await db.commit()
    return expense


async def batch_sync(db: AsyncSession, user: UserProfile, body: BatchRequest) -> list[BatchResult]:
    results = []
    for raw in body.items:
        request_id = raw.get("client_request_id") if isinstance(raw, dict) else None
        request_id = request_id if isinstance(request_id, str) and len(request_id) <= 64 else None
        try:
            item = ExpenseCreate.model_validate(raw)
            expense = await create_expense(db, user, item)
        except ValidationError:
            results.append(BatchResult(
                client_request_id=request_id, status="failed", code=40001, message="账单参数无效",
            ))
        except ApiError as error:
            await db.rollback()
            results.append(BatchResult(
                client_request_id=request_id, status="failed", code=error.code, message=error.message,
            ))
        else:
            results.append(BatchResult(
                client_request_id=request_id, status="synced", expense_id=expense.id,
            ))
    return results
