from collections.abc import Awaitable, Callable
from datetime import datetime
from functools import wraps
from typing import Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import ValidationError

from app.core.exceptions import ApiError
from app.db.expense_filter import ExpenseFilter
from app.db.uow import ledger_read
from app.mcp.context import current_auth, open_mcp_db
from app.mcp.helpers import (
    clean_tag_names,
    format_cents,
    parse_date_arg,
    parse_expense_time,
    parse_yuan_to_cents,
    resolve_category_id,
    resolve_category_ids_by_names,
    resolve_tag_ids_by_names,
    resolve_target_ledger,
    select_ledger_from_list,
    serialize_calendar,
    serialize_expense,
    serialize_ledger,
    serialize_statistics,
    serialize_today,
)
from app.repositories import categories as categories_repo
from app.repositories import expenses_read
from app.repositories import tags as tags_repo
from app.schemas.expense import ExpenseCreate, ExpenseUpdate
from app.services import (
    calendar_service,
    expense_queries,
    expense_service,
    ledger_service,
    stats_service,
)


def _guard[**P, R](func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    @wraps(func)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await func(*args, **kwargs)
        except ToolError:
            raise
        except ApiError as error:
            raise ToolError(error.message) from None
        except ValidationError as error:
            detail = error.errors()[0].get("msg", "参数校验失败") if error.errors() else "参数校验失败"
            raise ToolError(f"参数无效：{detail}") from None
    return wrapper


def _parse_uuid(value: str | None) -> UUID | None:
    if value is None or not value.strip():
        return None
    try:
        return UUID(value.strip())
    except ValueError:
        raise ToolError("client_request_id 必须是标准 UUID 字符串") from None


def _require_write_scope() -> None:
    auth = current_auth()
    if "write" not in auth.principal.scopes:
        raise ToolError("当前 MCP 密钥仅有只读权限（read），无法执行写入或修改操作")


def register_tools(mcp: FastMCP, *, allow_delete: bool = False) -> None:
    @mcp.tool(
        name="list_ledgers",
        description=(
            "列出当前用户有权限访问的所有账本（包含个人账本和共享账本），"
            "并标注哪一个是当前密钥的默认账本。"
        ),
    )
    @_guard
    async def list_ledgers() -> dict[str, Any]:
        auth = current_auth()
        async with open_mcp_db() as db:
            ledgers = await ledger_service.list_ledgers(db, auth.principal)
        default_id: int | None = None
        default_note = ""
        try:
            default_ledger = select_ledger_from_list(ledgers, auth.default_ledger_id)
            default_id = default_ledger.id
            default_note = f"省略 ledger / ledger_id 时将默认操作【{default_ledger.name}】（id={default_ledger.id}）"
        except ApiError as error:
            default_note = error.message
        return {
            "default_ledger_id": default_id,
            "default_note": default_note,
            "items": [
                {**serialize_ledger(item), "is_default": item.id == default_id}
                for item in ledgers
            ],
        }

    @mcp.tool(
        name="get_categories",
        description=(
            "获取目标账本可用的支出分类列表。在调用 create_expense 或 update_expense 前，"
            "如不确定合法分类名，应先调用此工具获取分类枚举。"
        ),
    )
    @_guard
    async def get_categories(
        ledger_id: int | None = None,
        ledger: str | None = None,
    ) -> dict[str, Any]:
        auth = current_auth()
        async with open_mcp_db() as db:
            target = await resolve_target_ledger(db, auth, ledger_id=ledger_id, ledger=ledger)
            async with ledger_read(db, auth.principal, target.id) as ctx:
                items = await categories_repo.list_categories(db, ctx.id)
        return {
            "ledger": serialize_ledger(target),
            "items": [
                {
                    "id": item.id,
                    "name": item.name,
                    "icon": item.icon,
                    "sort_order": item.sort_order,
                    "is_system": item.is_system,
                }
                for item in items
            ],
        }

    @mcp.tool(
        name="get_tags",
        description=(
            "获取目标账本已有标签列表（默认按使用频次降序）。"
            "记账前建议先查询并优先复用已有标签，保持标签口径一致。"
        ),
    )
    @_guard
    async def get_tags(
        keyword: str = "",
        sort: Literal["frequent", "recent"] = "frequent",
        limit: int = 30,
        ledger_id: int | None = None,
        ledger: str | None = None,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise ToolError("limit 必须在 1 到 100 之间")
        auth = current_auth()
        async with open_mcp_db() as db:
            target = await resolve_target_ledger(db, auth, ledger_id=ledger_id, ledger=ledger)
            async with ledger_read(db, auth.principal, target.id) as ctx:
                items = await tags_repo.list_tags(db, ctx.id, sort, None, keyword, limit)
        return {
            "ledger": serialize_ledger(target),
            "items": [
                {
                    "id": item.id,
                    "name": item.name,
                    "default_category_id": item.default_category_id,
                    "usage_count": item.usage_count,
                    "last_used_at": item.last_used_at.isoformat() if item.last_used_at else None,
                }
                for item in items
            ],
        }

    @mcp.tool(
        name="get_today_expenses",
        description=(
            "获取指定日期（默认目标账本时区的今天）的消费汇总、分类小计与账单明细。"
            "传 ledger='personal' 可直接查询个人账本。"
        ),
    )
    @_guard
    async def get_today_expenses(
        day: str | None = None,
        ledger_id: int | None = None,
        ledger: str | None = None,
    ) -> dict[str, Any]:
        parsed_day = parse_date_arg(day, "day")
        auth = current_auth()
        async with open_mcp_db() as db:
            target = await resolve_target_ledger(db, auth, ledger_id=ledger_id, ledger=ledger)
            async with ledger_read(db, auth.principal, target.id) as ctx:
                actual_day = parsed_day or datetime.now(ZoneInfo(ctx.timezone)).date()
                today = await expense_queries.today_expenses(db, ctx, actual_day)
        return serialize_today(target, today)

    @mcp.tool(
        name="query_expenses",
        description=(
            "按日期范围、分类名、包含标签、排除标签或备注关键词检索账单流水。"
            "修改账单前应先调用此工具获取准确的 expense_id 与 version。"
        ),
    )
    @_guard
    async def query_expenses(
        start_date: str | None = None,
        end_date: str | None = None,
        category_names: list[str] | None = None,
        include_tags: list[str] | None = None,
        exclude_tags: list[str] | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
        ledger_id: int | None = None,
        ledger: str | None = None,
    ) -> dict[str, Any]:
        if page < 1:
            raise ToolError("page 必须大于等于 1")
        if not 1 <= page_size <= 100:
            raise ToolError("page_size 必须在 1 到 100 之间")
        start = parse_date_arg(start_date, "start_date")
        end = parse_date_arg(end_date, "end_date")
        if start and end and start > end:
            raise ToolError("start_date 不能晚于 end_date")

        auth = current_auth()
        async with open_mcp_db() as db:
            target = await resolve_target_ledger(db, auth, ledger_id=ledger_id, ledger=ledger)
            async with ledger_read(db, auth.principal, target.id) as ctx:
                cat_ids = await resolve_category_ids_by_names(db, ctx.id, category_names)
                inc_ids, missing_inc = await resolve_tag_ids_by_names(db, ctx.id, include_tags)
                exc_ids, _ = await resolve_tag_ids_by_names(db, ctx.id, exclude_tags)
                if include_tags and clean_tag_names(include_tags) and not inc_ids:
                    return {
                        "ledger": serialize_ledger(target),
                        "total_count": 0,
                        "total_yuan": "0.00",
                        "total_cents": 0,
                        "page": page,
                        "page_size": page_size,
                        "unmatched_include_tags": missing_inc,
                        "items": [],
                    }
                filters = ExpenseFilter(
                    start_date=start,
                    end_date=end,
                    category_ids=cat_ids,
                    include_tag_ids=inc_ids,
                    exclude_tag_ids=exc_ids,
                    keyword=keyword,
                )
                result = await expenses_read.list_expenses(db, ctx, filters, page, page_size)
        return {
            "ledger": serialize_ledger(target),
            "total_count": result.total_count,
            "total_yuan": format_cents(result.total_cents),
            "total_cents": result.total_cents,
            "page": result.page,
            "page_size": result.page_size,
            "items": [serialize_expense(item) for item in result.items],
        }

    @mcp.tool(
        name="get_expense_statistics",
        description=(
            "获取指定日期区间的消费聚合统计：原始总支出、排除标签总额、净支出、日均、"
            "分类占比、标签排行、按日趋势（共享账本额外包含成员占比）。支持去重排除多个标签。"
        ),
    )
    @_guard
    async def get_expense_statistics(
        start_date: str,
        end_date: str,
        category_names: list[str] | None = None,
        include_tags: list[str] | None = None,
        exclude_tags: list[str] | None = None,
        ledger_id: int | None = None,
        ledger: str | None = None,
    ) -> dict[str, Any]:
        start = parse_date_arg(start_date, "start_date")
        end = parse_date_arg(end_date, "end_date")
        assert start is not None and end is not None
        if start > end:
            raise ToolError("start_date 不能晚于 end_date")
        if (end - start).days > 366:
            raise ToolError("统计日期跨度最多支持 366 天")

        auth = current_auth()
        async with open_mcp_db() as db:
            target = await resolve_target_ledger(db, auth, ledger_id=ledger_id, ledger=ledger)
            async with ledger_read(db, auth.principal, target.id) as ctx:
                cat_ids = await resolve_category_ids_by_names(db, ctx.id, category_names)
                inc_ids, missing_inc = await resolve_tag_ids_by_names(db, ctx.id, include_tags)
                exc_ids, _ = await resolve_tag_ids_by_names(db, ctx.id, exclude_tags)
                if include_tags and clean_tag_names(include_tags) and not inc_ids:
                    days_count = (end - start).days + 1
                    return {
                        "ledger": serialize_ledger(target),
                        "range": {
                            "start_date": start.isoformat(),
                            "end_date": end.isoformat(),
                            "days_count": days_count,
                        },
                        "summary": {
                            "raw_total_yuan": "0.00",
                            "raw_total_cents": 0,
                            "excluded_total_yuan": "0.00",
                            "excluded_total_cents": 0,
                            "net_total_yuan": "0.00",
                            "net_total_cents": 0,
                            "net_count": 0,
                            "daily_avg_yuan": "0.00",
                            "daily_avg_cents": 0,
                        },
                        "unmatched_include_tags": missing_inc,
                        "excluded_tags": [],
                        "category_breakdown": [],
                        "tag_ranking": [],
                        "daily_series": [],
                        "member_breakdown": [],
                    }
                filters = ExpenseFilter(
                    start_date=start,
                    end_date=end,
                    category_ids=cat_ids,
                    include_tag_ids=inc_ids,
                    exclude_tag_ids=exc_ids,
                )
                overview = await stats_service.overview(db, ctx, filters)
        return serialize_statistics(target, overview)

    @mcp.tool(
        name="get_monthly_calendar",
        description="获取指定年月的按日消费汇总与月度总支出。",
    )
    @_guard
    async def get_monthly_calendar(
        year: int,
        month: int,
        ledger_id: int | None = None,
        ledger: str | None = None,
    ) -> dict[str, Any]:
        if not 2000 <= year <= 2100 or not 1 <= month <= 12:
            raise ToolError("请提供有效的 year（2000~2100）和 month（1~12）")
        auth = current_auth()
        async with open_mcp_db() as db:
            target = await resolve_target_ledger(db, auth, ledger_id=ledger_id, ledger=ledger)
            async with ledger_read(db, auth.principal, target.id) as ctx:
                cal = await calendar_service.monthly_calendar(db, ctx.id, year, month)
        return serialize_calendar(target, cal)

    @mcp.tool(
        name="create_expense",
        description=(
            "记录一笔新支出（source 自动标记为 mcp）。默认记入当前密钥绑定的账本（通常为共享账本）；"
            "若用户要求记到个人账本，传 ledger='personal'。若传入的标签不存在会自动创建（最多 5 个）。"
            "重试同一笔请求时请复用相同的 client_request_id（UUID）以防重复记账。"
        ),
    )
    @_guard
    async def create_expense(
        amount_yuan: str | float,
        category_name: str | None = None,
        category_id: int | None = None,
        tags: list[str] | None = None,
        note: str = "",
        expense_time: str | None = None,
        client_request_id: str | None = None,
        ledger_id: int | None = None,
        ledger: str | None = None,
    ) -> dict[str, Any]:
        _require_write_scope()
        cents = parse_yuan_to_cents(amount_yuan)
        req_id = _parse_uuid(client_request_id) or uuid4()
        cleaned_tags = clean_tag_names(tags)
        if len(cleaned_tags) > 5:
            raise ToolError("每笔账单最多关联 5 个标签")
        auth = current_auth()
        async with open_mcp_db() as db:
            target = await resolve_target_ledger(db, auth, ledger_id=ledger_id, ledger=ledger)
            async with ledger_read(db, auth.principal, target.id) as ctx:
                resolved_category_id = await resolve_category_id(
                    db, ctx.id, category_id=category_id, category_name=category_name,
                )
                exp_date, exp_time = parse_expense_time(expense_time, ctx.timezone)
            body = ExpenseCreate(
                client_request_id=req_id,
                amount_cents=cents,
                category_id=resolved_category_id,
                tag_names=cleaned_tags,
                expense_date=exp_date,
                expense_time=exp_time,
                note=note.strip(),
            )
            created = await expense_service.create_expense(db, auth.principal, target.id, body)
            async with ledger_read(db, auth.principal, target.id) as ctx:
                today = await expense_queries.today_expenses(db, ctx, exp_date)
        return {
            "ledger": serialize_ledger(target),
            "expense": serialize_expense(created),
            "day_summary": {
                "date": exp_date.isoformat(),
                "total_yuan": format_cents(today.total_cents),
                "total_cents": today.total_cents,
                "count": today.count,
            },
        }

    @mcp.tool(
        name="update_expense",
        description=(
            "修改已有账单的金额、分类、标签、时间或备注。调用前应先用 query_expenses 或 get_today_expenses "
            "定位唯一的 expense_id（共享账本必须同时传入最新的 expected_version）。"
        ),
    )
    @_guard
    async def update_expense(
        expense_id: int,
        amount_yuan: str | float | None = None,
        category_name: str | None = None,
        category_id: int | None = None,
        tags: list[str] | None = None,
        note: str | None = None,
        expense_time: str | None = None,
        expected_version: int | None = None,
        client_request_id: str | None = None,
        ledger_id: int | None = None,
        ledger: str | None = None,
    ) -> dict[str, Any]:
        _require_write_scope()
        if expense_id < 1:
            raise ToolError("expense_id 必须为正整数")
        auth = current_auth()
        req_id = _parse_uuid(client_request_id)
        async with open_mcp_db() as db:
            target = await resolve_target_ledger(db, auth, ledger_id=ledger_id, ledger=ledger)
            if target.kind == "shared" and expected_version is None:
                raise ToolError(
                    "修改共享账本账单必须传入 expected_version（请先调用 query_expenses 或 get_today_expenses 获取最新 version）",
                )
            changes: dict[str, Any] = {}
            if req_id is not None:
                changes["client_request_id"] = req_id
            if amount_yuan is not None:
                changes["amount_cents"] = parse_yuan_to_cents(amount_yuan)
            if category_id is not None or (category_name is not None and category_name.strip()):
                async with ledger_read(db, auth.principal, target.id) as ctx:
                    changes["category_id"] = await resolve_category_id(
                        db, ctx.id, category_id=category_id, category_name=category_name,
                    )
            if tags is not None:
                cleaned_tags = clean_tag_names(tags)
                if len(cleaned_tags) > 5:
                    raise ToolError("每笔账单最多关联 5 个标签")
                changes["tag_names"] = cleaned_tags
            if note is not None:
                changes["note"] = note.strip()
            if expense_time is not None:
                exp_date, exp_time = parse_expense_time(expense_time, target.timezone)
                changes["expense_date"] = exp_date
                changes["expense_time"] = exp_time
            if not any(key != "client_request_id" for key in changes):
                raise ToolError("请至少提供一个需要修改的字段（amount_yuan / category_name / tags / note / expense_time）")
            body = ExpenseUpdate.model_validate(changes)
            updated = await expense_service.update_expense(
                db, auth.principal, target.id, expense_id, body, expected_version=expected_version,
            )
        return {
            "ledger": serialize_ledger(target),
            "expense": serialize_expense(updated),
        }

    if allow_delete:
        @mcp.tool(
            name="delete_expense",
            description="软删除指定 expense_id 账单（可恢复）。必须先确认目标账单并显式传 confirm=true。",
        )
        @_guard
        async def delete_expense(
            expense_id: int,
            confirm: bool = False,
            ledger_id: int | None = None,
            ledger: str | None = None,
        ) -> dict[str, Any]:
            _require_write_scope()
            if not confirm:
                raise ToolError("删除账单前请向用户确认目标账单，并显式传入 confirm=true")
            if expense_id < 1:
                raise ToolError("expense_id 必须为正整数")
            auth = current_auth()
            async with open_mcp_db() as db:
                target = await resolve_target_ledger(db, auth, ledger_id=ledger_id, ledger=ledger)
                await expense_service.delete_expense(db, auth.principal, target.id, expense_id)
            return {"ledger": serialize_ledger(target), "deleted": True, "expense_id": expense_id}

        @mcp.tool(
            name="restore_expense",
            description="恢复刚刚软删除的指定 expense_id 账单。",
        )
        @_guard
        async def restore_expense(
            expense_id: int,
            ledger_id: int | None = None,
            ledger: str | None = None,
        ) -> dict[str, Any]:
            _require_write_scope()
            if expense_id < 1:
                raise ToolError("expense_id 必须为正整数")
            auth = current_auth()
            async with open_mcp_db() as db:
                target = await resolve_target_ledger(db, auth, ledger_id=ledger_id, ledger=ledger)
                restored = await expense_service.restore_expense(db, auth.principal, target.id, expense_id)
            return {"ledger": serialize_ledger(target), "restored": True, "expense": serialize_expense(restored)}
