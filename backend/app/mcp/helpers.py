from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApiError
from app.mcp.context import McpAuthContext
from app.repositories import categories as categories_repo
from app.repositories import tags as tags_repo
from app.schemas.calendar import CalendarMonth
from app.schemas.expense import LedgerTodayExpenses, SharedExpense
from app.schemas.ledger import LedgerSummary
from app.schemas.statistics import SharedStatisticsOverview
from app.services import ledger_service

MAX_AMOUNT_CENTS = 99_999_999
PERSONAL_ALIASES = {"personal", "个人", "个人账本", "我的个人账本", "个人账簿", "my"}


def format_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    absolute = abs(cents)
    return f"{sign}{absolute // 100}.{absolute % 100:02d}"


def parse_yuan_to_cents(amount_yuan: str | float | Decimal) -> int:
    if isinstance(amount_yuan, bool):
        raise ApiError(400, 40001, "金额必须为正数，最多两位小数")
    raw = str(amount_yuan).strip()
    if not raw:
        raise ApiError(400, 40001, "金额不能为空")
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise ApiError(400, 40001, f"金额格式无效：{amount_yuan}") from error
    if not value.is_finite() or value <= 0:
        raise ApiError(400, 40001, "金额必须大于 0")
    scaled = value * 100
    if scaled != scaled.to_integral_value():
        raise ApiError(400, 40001, "金额最多支持两位小数")
    cents = int(scaled)
    if cents < 1 or cents > MAX_AMOUNT_CENTS:
        raise ApiError(400, 40001, "金额超出允许范围（0.01 ~ 999999.99 元）")
    return cents


def parse_date_arg(value: str | None, field_name: str) -> date | None:
    if value is None or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as error:
        raise ApiError(400, 40001, f"{field_name} 必须是 YYYY-MM-DD 格式") from error


def parse_expense_time(value: str | None, timezone: str) -> tuple[date, datetime]:
    tz = ZoneInfo(timezone)
    if value is None or not value.strip():
        now = datetime.now(tz)
        return now.date(), now
    raw = value.strip()
    if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        try:
            day = date.fromisoformat(raw)
        except ValueError as error:
            raise ApiError(400, 40001, "expense_time 日期格式无效，应为 YYYY-MM-DD 或 ISO-8601 时间") from error
        now = datetime.now(tz)
        if day == now.date():
            return day, now
        return day, datetime(day.year, day.month, day.day, 12, 0, 0, tzinfo=tz)
    normalized = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as error:
        raise ApiError(
            400, 40001, "expense_time 格式无效，支持 YYYY-MM-DD、YYYY-MM-DD HH:MM 或 ISO-8601 时间",
        ) from error
    moment = parsed.replace(tzinfo=tz) if parsed.tzinfo is None else parsed.astimezone(tz)
    return moment.date(), moment


def serialize_ledger(ledger: LedgerSummary) -> dict[str, Any]:
    return {
        "id": ledger.id,
        "name": ledger.name,
        "kind": ledger.kind,
        "role": ledger.role,
        "timezone": ledger.timezone,
        "member_count": ledger.member_count,
    }


def select_ledger_from_list(
    ledgers: list[LedgerSummary],
    default_ledger_id: int | None,
    *,
    ledger_id: int | None = None,
    ledger: str | None = None,
) -> LedgerSummary:
    if not ledgers:
        raise ApiError(401, 40101, "当前账号没有可用账本")

    if ledger_id is not None:
        matched = next((item for item in ledgers if item.id == ledger_id), None)
        if matched is None:
            raise ApiError(403, 40302, f"无权访问账本 {ledger_id} 或账本不存在")
        return matched

    if ledger is not None and ledger.strip():
        selector = ledger.strip()
        lowered = selector.lower()
        if lowered in PERSONAL_ALIASES:
            personal = next((item for item in ledgers if item.kind == "personal"), None)
            if personal is None:
                raise ApiError(404, 40401, "未找到个人账本")
            return personal
        if lowered != "default":
            if selector.isdigit():
                target_id = int(selector)
                matched = next((item for item in ledgers if item.id == target_id), None)
                if matched is not None:
                    return matched
                raise ApiError(403, 40302, f"无权访问账本 {target_id} 或账本不存在")
            exact = [item for item in ledgers if item.name.strip().lower() == lowered]
            if len(exact) == 1:
                return exact[0]
            fuzzy = [item for item in ledgers if lowered in item.name.strip().lower()]
            if len(fuzzy) == 1:
                return fuzzy[0]
            options = "、".join(f"{item.name}(id={item.id})" for item in ledgers)
            raise ApiError(400, 40001, f"未唯一匹配到账本“{selector}”，可用账本：{options}")

    if default_ledger_id is not None:
        bound = next((item for item in ledgers if item.id == default_ledger_id), None)
        if bound is None:
            raise ApiError(
                409, 40902,
                "当前密钥绑定的默认账本已不可用（可能已退出共享账本），请在小程序更换密钥默认账本，或显式传入 ledger='personal' / ledger_id",
            )
        return bound

    shared = [item for item in ledgers if item.kind == "shared"]
    if len(shared) == 1:
        return shared[0]
    if not shared:
        personal = next((item for item in ledgers if item.kind == "personal"), None)
        return personal or ledgers[0]
    options = "、".join(f"{item.name}(id={item.id})" for item in ledgers)
    raise ApiError(
        400, 40001,
        f"你加入了多个共享账本（{options}），请在小程序为密钥绑定默认账本，或在调用时指定 ledger_id / ledger='personal'",
    )


async def resolve_target_ledger(
    db: AsyncSession,
    auth: McpAuthContext,
    *,
    ledger_id: int | None = None,
    ledger: str | None = None,
) -> LedgerSummary:
    # End the lookup transaction before the tool opens its authorized read/write transaction.
    async with db.begin():
        ledgers = await ledger_service.list_ledgers(db, auth.principal)
    return select_ledger_from_list(ledgers, auth.default_ledger_id, ledger_id=ledger_id, ledger=ledger)


async def resolve_category_id(
    db: AsyncSession,
    ledger_id: int,
    *,
    category_id: int | None = None,
    category_name: str | None = None,
) -> int:
    available = await categories_repo.list_categories(db, ledger_id)
    if category_id is not None:
        if any(item.id == category_id for item in available):
            return category_id
        options = "、".join(f"{item.name}(id={item.id})" for item in available)
        raise ApiError(400, 40001, f"分类 id={category_id} 不存在，可用分类：{options}")
    if category_name is not None and category_name.strip():
        target = category_name.strip().lower()
        matched = next((item for item in available if item.name.strip().lower() == target), None)
        if matched is not None:
            return matched.id
        options = "、".join(item.name for item in available)
        raise ApiError(400, 40001, f"未找到分类“{category_name.strip()}”，可用分类：{options}")
    options = "、".join(item.name for item in available)
    raise ApiError(400, 40001, f"请提供 category_name 或 category_id，可用分类：{options}")


async def resolve_category_ids_by_names(
    db: AsyncSession, ledger_id: int, names: list[str] | None,
) -> list[int]:
    if not names:
        return []
    available = await categories_repo.list_categories(db, ledger_id)
    by_name = {item.name.strip().lower(): item.id for item in available}
    resolved: list[int] = []
    missing: list[str] = []
    for raw in names:
        cleaned = raw.strip()
        if not cleaned:
            continue
        found = by_name.get(cleaned.lower())
        if found is None:
            missing.append(cleaned)
        elif found not in resolved:
            resolved.append(found)
    if missing:
        options = "、".join(item.name for item in available)
        raise ApiError(400, 40001, f"未找到分类：{', '.join(missing)}；可用分类：{options}")
    return resolved


async def resolve_tag_ids_by_names(
    db: AsyncSession, ledger_id: int, names: list[str] | None,
) -> tuple[list[int], list[str]]:
    if not names:
        return [], []
    cleaned_names = [raw.strip().lstrip("#").strip() for raw in names if raw and raw.strip().lstrip("#").strip()]
    if not cleaned_names:
        return [], []
    all_tags = await tags_repo.list_tags(db, ledger_id, "frequent", None, "", 500)
    by_name = {item.name.strip().lower(): item.id for item in all_tags}
    found_ids: list[int] = []
    missing: list[str] = []
    for name in cleaned_names:
        tag_id = by_name.get(name.lower())
        if tag_id is None:
            missing.append(name)
        elif tag_id not in found_ids:
            found_ids.append(tag_id)
    return found_ids, missing


def clean_tag_names(tags: list[str] | None) -> list[str]:
    if not tags:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        name = raw.strip().lstrip("#").strip()
        if not name:
            continue
        lowered = name.lower()
        if lowered not in seen:
            seen.add(lowered)
            cleaned.append(name)
    return cleaned


def serialize_expense(item: SharedExpense) -> dict[str, Any]:
    return {
        "id": item.id,
        "amount_yuan": format_cents(item.amount_cents),
        "amount_cents": item.amount_cents,
        "category": {"id": item.category.id, "name": item.category.name},
        "tags": [{"id": tag.id, "name": tag.name} for tag in item.tags],
        "expense_date": item.expense_date.isoformat(),
        "expense_time": item.expense_time.isoformat(),
        "note": item.note,
        "source": item.source,
        "version": item.version,
        "created_by": {"user_id": item.created_by.user_id, "nickname": item.created_by.nickname},
    }


def serialize_today(ledger: LedgerSummary, today: LedgerTodayExpenses) -> dict[str, Any]:
    return {
        "ledger": serialize_ledger(ledger),
        "date": today.date.isoformat(),
        "total_yuan": format_cents(today.total_cents),
        "total_cents": today.total_cents,
        "count": today.count,
        "category_summary": [
            {
                "category_id": item.category_id,
                "category_name": item.category_name,
                "amount_yuan": format_cents(item.amount_cents),
                "amount_cents": item.amount_cents,
                "ratio": item.ratio,
            }
            for item in today.category_summary
        ],
        "items": [serialize_expense(item) for item in today.items],
    }


def serialize_statistics(ledger: LedgerSummary, stats: SharedStatisticsOverview) -> dict[str, Any]:
    return {
        "ledger": serialize_ledger(ledger),
        "range": {
            "start_date": stats.range.start_date.isoformat(),
            "end_date": stats.range.end_date.isoformat(),
            "days_count": stats.range.days_count,
        },
        "summary": {
            "raw_total_yuan": format_cents(stats.summary.raw_total_cents),
            "raw_total_cents": stats.summary.raw_total_cents,
            "excluded_total_yuan": format_cents(stats.summary.excluded_total_cents),
            "excluded_total_cents": stats.summary.excluded_total_cents,
            "net_total_yuan": format_cents(stats.summary.net_total_cents),
            "net_total_cents": stats.summary.net_total_cents,
            "net_count": stats.summary.net_count,
            "daily_avg_yuan": format_cents(stats.summary.daily_avg_cents),
            "daily_avg_cents": stats.summary.daily_avg_cents,
        },
        "excluded_tags": [
            {
                "tag_id": tag.tag_id,
                "tag_name": tag.tag_name,
                "amount_yuan": format_cents(tag.amount_cents),
                "amount_cents": tag.amount_cents,
                "count": tag.count,
            }
            for tag in stats.excluded_tags
        ],
        "category_breakdown": [
            {
                "category_id": item.category_id,
                "category_name": item.category_name,
                "amount_yuan": format_cents(item.amount_cents),
                "amount_cents": item.amount_cents,
                "count": item.count,
                "ratio": item.ratio,
            }
            for item in stats.category_breakdown
        ],
        "tag_ranking": [
            {
                "tag_id": item.tag_id,
                "tag_name": item.tag_name,
                "amount_yuan": format_cents(item.amount_cents),
                "amount_cents": item.amount_cents,
                "count": item.count,
            }
            for item in stats.tag_ranking
        ],
        "daily_series": [
            {
                "date": item.date.isoformat(),
                "amount_yuan": format_cents(item.amount_cents),
                "amount_cents": item.amount_cents,
                "count": item.count,
            }
            for item in stats.daily_series
        ],
        "member_breakdown": [
            {
                "user_id": item.user_id,
                "nickname": item.nickname,
                "amount_yuan": format_cents(item.amount_cents),
                "amount_cents": item.amount_cents,
                "count": item.count,
                "ratio": item.ratio,
            }
            for item in stats.member_breakdown
        ],
    }


def serialize_calendar(ledger: LedgerSummary, cal: CalendarMonth) -> dict[str, Any]:
    return {
        "ledger": serialize_ledger(ledger),
        "year": cal.year,
        "month": cal.month,
        "month_total_yuan": format_cents(cal.month_total_cents),
        "month_total_cents": cal.month_total_cents,
        "days": [
            {
                "date": item.date.isoformat(),
                "total_yuan": format_cents(item.total_cents),
                "total_cents": item.total_cents,
                "count": item.count,
            }
            for item in cal.days
        ],
    }
