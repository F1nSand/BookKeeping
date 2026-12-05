from datetime import date, datetime
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.core.principal import LedgerContext
from app.db.mysql import utc_datetime
from app.db.uow import ledger_write
from app.repositories import expenses_write as expenses
from app.repositories import tags
from app.repositories.categories import require_selectable_category
from app.repositories.expenses_read import get_expense
from app.schemas.catalog import TagCreate
from app.schemas.expense import (
    BatchRequest,
    BatchResult,
    ExpenseCreate,
    ExpenseUpdate,
    SharedExpense,
)


def _local_date(day: date | None, moment: datetime, timezone: str) -> date:
    actual = moment.astimezone(ZoneInfo(timezone)).date()
    if day is not None and day != actual:
        raise ApiError(400, 40001, "账单日期和发生时间不一致")
    return actual


async def _resolve_tags(db: AsyncSession, ledger_id: int, ids: list[int], names: list[str]) -> set[int]:
    tag_ids = set(ids)
    if tag_ids and await tags.lock_active_ids(db, ledger_id, tag_ids) != tag_ids:
        raise ApiError(400, 40001, "标签不存在或已删除")
    if len(tag_ids) > 5:
        raise ApiError(400, 40001, "每笔账单最多关联 5 个标签")
    for name in sorted(set(names), key=str.lower):
        tag = await tags.resolve_tag(db, ledger_id, TagCreate(name=name))
        tag_ids.add(tag.id)
        if len(tag_ids) > 5:
            raise ApiError(400, 40001, "每笔账单最多关联 5 个标签")
    return tag_ids


async def _create(db: AsyncSession, ledger: LedgerContext, body: ExpenseCreate) -> int:
    key = str(body.client_request_id)
    expense_id = await expenses.find_request(db, ledger.id, key)
    if expense_id is None:
        try:
            _local_date(body.expense_date, body.expense_time, ledger.timezone)
            category_scope_id = await require_selectable_category(db, ledger.id, body.category_id)
        except ApiError:
            expense_id = await expenses.find_request(db, ledger.id, key)
            if expense_id is None:
                raise
        else:
            expense_id = await expenses.insert_expense(
                db, ledger.id, ledger.principal.user_id, ledger.principal.source, body, category_scope_id,
            )
            if expense_id is None:
                expense_id = await expenses.find_request(db, ledger.id, key)
            else:
                resolved = await _resolve_tags(db, ledger.id, body.tag_ids, body.tag_names)
                await expenses.replace_tags(db, ledger.id, expense_id, resolved)
    if expense_id is None:
        raise ApiError(500, 50000, "账单暂不可用")
    return expense_id


@ledger_write
async def create_expense(db: AsyncSession, ledger: LedgerContext, body: ExpenseCreate) -> SharedExpense:
    return await get_expense(db, ledger, await _create(db, ledger, body))


async def _replay_patch(
    db: AsyncSession, ledger: LedgerContext, expense_id: int, prior_id: int,
) -> SharedExpense:
    if prior_id != expense_id:
        raise ApiError(409, 40901, "该请求编号已用于另一笔账单")
    return await get_expense(db, ledger, expense_id)


@ledger_write
async def update_expense(
    db: AsyncSession, ledger: LedgerContext, expense_id: int, body: ExpenseUpdate,
    *, expected_version: int | None = None,
) -> SharedExpense:
    request_key = str(body.client_request_id) if body.client_request_id is not None else None
    prior_id = await expenses.find_patch(db, ledger.id, request_key) if request_key else None
    if prior_id is not None:
        return await _replay_patch(db, ledger, expense_id, prior_id)

    category_scope_id = None
    if body.category_id is not None:
        category_scope_id = await require_selectable_category(db, ledger.id, body.category_id)
    current = await expenses.lock_expense(db, ledger.id, expense_id)
    if request_key:
        prior_id = (
            await expenses.reserve_patch(db, ledger.id, expense_id, request_key)
            if current is not None else await expenses.find_patch(db, ledger.id, request_key)
        )
        if prior_id is not None:
            return await _replay_patch(db, ledger, expense_id, prior_id)
    if current is None:
        raise ApiError(404, 40401, "账单不存在")
    current_time, version = current
    if ledger.shared and expected_version != version:
        raise ApiError(409, 40901, "账单已被修改，请刷新后重试")

    expense_time = body.expense_time
    if expense_time is None and body.expense_date is not None:
        local = current_time.astimezone(ZoneInfo(ledger.timezone))
        expense_time = datetime.combine(body.expense_date, local.timetz())
    changes: dict[str, int | str | date] = {}
    if expense_time is not None:
        changes["expense_time"] = utc_datetime(expense_time).replace(tzinfo=None)
        changes["expense_date"] = _local_date(body.expense_date, expense_time, ledger.timezone)
    if body.amount_cents is not None:
        changes["amount_cents"] = body.amount_cents
    if body.category_id is not None and category_scope_id is not None:
        changes["category_id"] = body.category_id
        changes["category_scope_id"] = category_scope_id
    if body.note is not None:
        changes["note"] = body.note
    replace_tags = body.tag_ids is not None or body.tag_names is not None
    if changes or replace_tags:
        await expenses.update_expense(db, ledger.id, expense_id, changes)
    if replace_tags:
        resolved = await _resolve_tags(db, ledger.id, body.tag_ids or [], body.tag_names or [])
        await expenses.replace_tags(db, ledger.id, expense_id, resolved)
    return await get_expense(db, ledger, expense_id)


async def _require_shared_creator(db: AsyncSession, ledger: LedgerContext, expense_id: int) -> None:
    if ledger.shared and ledger.role != "admin":
        creator = await expenses.creator_id(db, ledger.id, expense_id)
        if creator is not None and creator != ledger.principal.user_id:
            raise ApiError(403, 40301, "仅创建者或管理员可删除或恢复账单")


@ledger_write
async def delete_expense(db: AsyncSession, ledger: LedgerContext, expense_id: int) -> None:
    await _require_shared_creator(db, ledger, expense_id)
    if await expenses.delete_expense(db, ledger.id, expense_id) is None:
        raise ApiError(404, 40401, "账单不存在")


@ledger_write
async def restore_expense(db: AsyncSession, ledger: LedgerContext, expense_id: int) -> SharedExpense:
    await _require_shared_creator(db, ledger, expense_id)
    if await expenses.restore_expense(db, ledger.id, expense_id) is None:
        raise ApiError(404, 40401, "没有可恢复的账单")
    return await get_expense(db, ledger, expense_id)


@ledger_write
async def batch_sync(db: AsyncSession, ledger: LedgerContext, body: BatchRequest) -> list[BatchResult]:
    results: list[BatchResult] = []
    for raw in body.items:
        request_id = raw.get("client_request_id") if isinstance(raw, dict) else None
        request_id = request_id if isinstance(request_id, str) and len(request_id) <= 64 else None
        try:
            item = ExpenseCreate.model_validate(raw)
            async with db.begin_nested():
                expense_id = await _create(db, ledger, item)
        except ValidationError:
            results.append(BatchResult(
                client_request_id=request_id, status="failed", code=40001, message="账单参数无效",
            ))
        except ApiError as error:
            results.append(BatchResult(
                client_request_id=request_id, status="failed", code=error.code, message=error.message,
            ))
        else:
            results.append(BatchResult(client_request_id=request_id, status="synced", expense_id=expense_id))
    return results
