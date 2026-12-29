import unittest
from datetime import date

from app.core.exceptions import ApiError
from app.mcp.helpers import (
    clean_tag_names,
    format_cents,
    parse_expense_time,
    parse_yuan_to_cents,
    select_ledger_from_list,
)
from app.schemas.ledger import LedgerSummary
from app.services.api_token_service import generate_pat, hash_pat, is_pat_format


def _ledger(ledger_id: int, kind: str, name: str) -> LedgerSummary:
    return LedgerSummary(
        id=ledger_id,
        kind="shared" if kind == "shared" else "personal",
        name=name,
        timezone="Asia/Shanghai",
        role="admin",
        member_count=2 if kind == "shared" else 1,
    )


class McpHelperTests(unittest.TestCase):
    def test_amount_parsing_and_formatting(self):
        self.assertEqual(parse_yuan_to_cents("18.88"), 1888)
        self.assertEqual(parse_yuan_to_cents(28.5), 2850)
        self.assertEqual(parse_yuan_to_cents(1), 100)
        self.assertEqual(parse_yuan_to_cents("0.01"), 1)
        self.assertEqual(parse_yuan_to_cents("999999.99"), 99_999_999)
        self.assertEqual(format_cents(0), "0.00")
        self.assertEqual(format_cents(1888), "18.88")
        self.assertEqual(format_cents(-5), "-0.05")

        for invalid in (0, -1, "0.00", "1.234", "1000000", "abc", "", True, False):
            with self.assertRaises(ApiError):
                parse_yuan_to_cents(invalid)

    def test_expense_time_parsing_respects_timezone(self):
        day, moment = parse_expense_time("2026-12-28T16:30:00Z", "Asia/Shanghai")
        self.assertEqual(day, date(2026, 12, 29))
        self.assertEqual(moment.hour, 0)
        self.assertEqual(moment.minute, 30)

        hist_day, hist_moment = parse_expense_time("2026-01-15", "Asia/Shanghai")
        self.assertEqual(hist_day, date(2026, 1, 15))
        self.assertEqual(hist_moment.hour, 12)

        naive_day, naive_moment = parse_expense_time("2026-12-28 18:45", "Asia/Shanghai")
        self.assertEqual(naive_day, date(2026, 12, 28))
        self.assertEqual(naive_moment.hour, 18)
        self.assertEqual(naive_moment.minute, 45)

    def test_clean_tag_names_deduplicates_and_strips_hash(self):
        self.assertEqual(clean_tag_names([" #水果 ", "水果", "奶茶", ""]), ["水果", "奶茶"])

    def test_pat_generation_and_validation(self):
        raw, prefix, digest = generate_pat()
        self.assertTrue(raw.startswith("qb_pat_"))
        self.assertTrue(is_pat_format(raw))
        self.assertEqual(prefix, raw[:14])
        self.assertEqual(digest, hash_pat(raw))
        self.assertEqual(len(digest), 64)
        self.assertFalse(is_pat_format("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.abc.def"))
        self.assertFalse(is_pat_format("qb_pat_short"))

    def test_default_ledger_resolution_tiers(self):
        personal = _ledger(1, "personal", "个人账本")
        home = _ledger(2, "shared", "家庭共享账本")
        trip = _ledger(3, "shared", "云南旅行")

        # 1) Smart fallback prefers the sole shared ledger when unbound
        self.assertEqual(select_ledger_from_list([personal, home], None).id, 2)
        # 2) Smart fallback uses personal ledger when no shared ledger exists
        self.assertEqual(select_ledger_from_list([personal], None).id, 1)
        # 3) Multiple shared ledgers with no binding raises clear error
        with self.assertRaises(ApiError):
            select_ledger_from_list([personal, home, trip], None)
        # 4) Explicit personal shortcut overrides shared default
        self.assertEqual(select_ledger_from_list([personal, home], 2, ledger="personal").id, 1)
        self.assertEqual(select_ledger_from_list([personal, home], 2, ledger="个人账本").id, 1)
        # 5) Explicit ledger name or id
        self.assertEqual(select_ledger_from_list([personal, home, trip], 2, ledger="云南旅行").id, 3)
        self.assertEqual(select_ledger_from_list([personal, home, trip], 2, ledger_id=1).id, 1)
        # 6) Bound default ledger works even with multiple shared ledgers
        self.assertEqual(select_ledger_from_list([personal, home, trip], 3).id, 3)
        # 7) Revoked/left bound shared ledger refuses silent fallback to personal
        with self.assertRaises(ApiError) as ctx:
            select_ledger_from_list([personal], 2)
        self.assertEqual(ctx.exception.code, 40902)
