import asyncio
from uuid import uuid4

from .support import PostgreSQLCase


class ExpensesTests(PostgreSQLCase):
    def test_expense_lifecycle(self):
        self.runner.run(self.check_expense_lifecycle())

    async def check_expense_lifecycle(self):
        payload = {
            "client_request_id": str(uuid4()), "amount_cents": 1250,
            "category_id": self.fallback_id, "expense_date": "2026-11-30",
            "expense_time": "2026-11-29T16:05:00Z", "tag_names": ["夜宵", "奶茶"],
        }
        first, second = await asyncio.gather(
            self.request("POST", "expenses", json=payload),
            self.request("POST", "expenses", json=payload),
        )
        self.assertEqual(first["data"], second["data"])
        expense = first["data"]
        expense_id = expense["id"]
        self.assertTrue(expense["expense_time"].endswith("+08:00"))
        self.assertEqual(self.sql.execute("SELECT sum(usage_count) FROM tags").fetchone()[0], 2)
        tag_ids = ",".join(str(tag["id"]) for tag in expense["tags"])
        day = (await self.request("GET", "expenses/today?date=2026-11-30"))["data"]
        self.assertEqual((day["count"], day["total_cents"]), (1, 1250))
        hidden = (await self.request("GET", "expenses/today?date=2026-11-30", user_id=self.other_id))["data"]
        self.assertEqual(hidden["items"], [])
        query = f"expenses?include_tag_ids={tag_ids}&page=2&page_size=1"
        page = (await self.request("GET", query))["data"]
        self.assertEqual((page["total_count"], page["total_cents"], page["items"]), (1, 1250, []))
        excluded = (await self.request("GET", f"{query}&exclude_tag_ids={tag_ids}"))["data"]
        self.assertEqual(excluded["total_cents"], 0)

        path = f"expenses/{expense_id}"
        await self.request("DELETE", path, 404, user_id=self.other_id)
        request_id = str(uuid4())
        change = {"client_request_id": request_id, "amount_cents": 1500, "tag_ids": []}
        updated = (await self.request("PATCH", path, json=change))["data"]
        self.assertEqual((updated["amount_cents"], updated["tags"]), (1500, []))
        await self.request("PATCH", path, json={"amount_cents": 1700})
        replay = (await self.request("PATCH", path, json=change))["data"]
        self.assertEqual(replay["amount_cents"], 1700)
        moved = (await self.request("PATCH", path, json={"expense_date": "2026-11-28"}))["data"]
        self.assertEqual(moved["expense_time"], "2026-11-28T00:05:00+08:00")

        await self.request("DELETE", path)
        await self.request("POST", "expenses", json=payload)
        self.assertEqual((await self.request("GET", "expenses"))["data"]["total_count"], 0)
        restored = (await self.request("POST", f"{path}/restore"))["data"]
        self.assertEqual(restored["id"], expense_id)
        await self.request("DELETE", path)
        self.sql.execute("UPDATE expenses SET deleted_at = NOW() - INTERVAL '25 hours' WHERE id = %s", (expense_id,))
        await self.request("POST", f"{path}/restore", 404)

    def test_expense_batch_keeps_valid_records(self):
        self.runner.run(self.check_expense_batch())

    async def check_expense_batch(self):
        payload = {
            "client_request_id": str(uuid4()), "amount_cents": 99,
            "category_id": self.fallback_id, "expense_date": "2026-11-30",
            "expense_time": "2026-11-30T12:00:00+08:00",
        }
        too_many_tags = {
            **payload, "client_request_id": str(uuid4()),
            "tag_names": ["One", "Two", "Three", "Four", "Five", "Six"],
        }
        results = (await self.request(
            "POST", "expenses/batch-sync",
            json={"items": [{**payload, "amount_cents": 0}, too_many_tags, payload, payload]},
        ))["data"]["results"]
        self.assertEqual([result["status"] for result in results], ["failed", "failed", "synced", "synced"])
        self.assertEqual(results[2]["expense_id"], results[3]["expense_id"])
        self.assertEqual(self.sql.execute("SELECT count(*) FROM tags").fetchone()[0], 0)
        self.assertEqual(self.sql.execute("SELECT count(*) FROM expenses").fetchone()[0], 1)
        await self.request("POST", "expenses", 400, json={
            **payload, "client_request_id": str(uuid4()), "expense_date": "2026-11-29",
        })
