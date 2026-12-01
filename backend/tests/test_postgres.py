import asyncio
import os
import unittest
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.core.security import issue_access_token
from app.db.session import get_db_session
from app.main import app

TEST_DB_URL = os.getenv("TEST_DB_URL")
TEST_KEY = "catalog-integration-test-signing-key"
SCHEMA_SQL = Path(__file__).resolve().parents[2] / "docs" / "schema.sql"


@unittest.skipUnless(TEST_DB_URL, "Set TEST_DB_URL to run PostgreSQL integration tests")
class PostgreSQLTests(unittest.TestCase):

    def test_statistics_excludes_each_expense_once_and_keeps_details_consistent(self):
        self.runner.run(self.check_statistics())

    async def check_statistics(self):
        payload = {
            "category_id": self.fallback_id, "expense_date": "2024-02-26",
            "expense_time": "2024-02-26T12:00:00+08:00",
        }

        async def add(amount, tags, user_id=None):
            return (await self.request("POST", "expenses", user_id=user_id, json={
                **payload, "client_request_id": str(uuid4()),
                "amount_cents": amount, "tag_names": tags,
            }))["data"]

        overlap = await add(1250, ["交通", "固定", "午餐"])
        kept = await add(250, ["午餐"])
        await add(100, ["地铁"])
        await add(5000, ["午餐"], self.other_id)
        deleted = await add(999, ["午餐"])
        await self.request("DELETE", f"expenses/{deleted['id']}")
        ids = {tag["name"]: tag["id"] for tag in overlap["tags"]}
        params = f"start_date=2024-02-26&end_date=2024-02-29&exclude_tag_ids={ids['交通']},{ids['固定']}"
        data = (await self.request("GET", "statistics/overview?" + params))["data"]
        self.assertEqual(data["summary"], {
            "raw_total_cents": 1600, "excluded_total_cents": 1250, "net_total_cents": 350,
            "net_count": 2, "daily_avg_cents": 88,
        })
        self.assertEqual([day["amount_cents"] for day in data["daily_series"]], [350, 0, 0, 0])
        self.assertEqual([item["amount_cents"] for item in data["excluded_tags"]], [1250, 1250])
        self.assertEqual(data["category_breakdown"][0]["ratio"], 1)
        self.assertEqual([tag["tag_name"] for tag in data["tag_ranking"]], ["午餐", "地铁"])
        filtered = (await self.request(
            "GET", f"statistics/overview?{params}&include_tag_ids={ids['午餐']},{ids['交通']}",
        ))["data"]
        self.assertEqual(filtered["summary"]["raw_total_cents"], 1500)
        self.assertEqual(filtered["summary"]["net_total_cents"], 250)
        self.assertEqual(filtered["tag_ranking"][0]["amount_cents"], 250)
        detail = (await self.request("GET", f"statistics/tags/{ids['午餐']}?{params}"))["data"]
        self.assertEqual((detail["total_cents"], detail["count"]), (250, 1))
        self.assertEqual([item["id"] for item in detail["items"]], [kept["id"]])
        await self.request("GET", f"statistics/tags/{ids['午餐']}?{params}", 404, user_id=self.other_id)

        empty = (await self.request("GET", "statistics/overview?start_date=2024-03-01&end_date=2024-03-02"))["data"]
        self.assertEqual(empty["summary"]["net_total_cents"], 0)
        self.assertEqual([day["count"] for day in empty["daily_series"]], [0, 0])
        await self.request("GET", "statistics/overview?start_date=2024-03-02&end_date=2024-03-01", 400)


    def test_calendar_month_groups_active_owned_records(self):
        self.runner.run(self.check_calendar_month())

    async def check_calendar_month(self):
        payload = {
            "amount_cents": 1250, "category_id": self.fallback_id,
            "expense_date": "2026-11-01", "expense_time": "2026-11-01T12:00:00+08:00",
        }

        async def add(user_id=None, **changes):
            response = await self.request("POST", "expenses", user_id=user_id, json={
                **payload, "client_request_id": str(uuid4()), **changes,
            })
            return response["data"]["id"]

        await add()
        await add(amount_cents=250)
        deleted = await add(amount_cents=99)
        await self.request("DELETE", f"expenses/{deleted}")
        await add(self.other_id)
        await add(expense_date="2026-12-01", expense_time="2026-12-01T12:00:00+08:00")
        await add(amount_cents=200, expense_date="2026-11-30", expense_time="2026-11-30T12:00:00+08:00")
        month = (await self.request("GET", "calendar/month?year=2026&month=11"))["data"]
        self.assertEqual(month["month_total_cents"], 1700)
        self.assertEqual(month["days"], [
            {"date": "2026-11-01", "total_cents": 1500, "count": 2},
            {"date": "2026-11-30", "total_cents": 200, "count": 1},
        ])
        february = (await self.request("GET", "calendar/month?year=2024&month=2"))["data"]
        self.assertEqual((february["month_total_cents"], february["days"]), (0, []))
        await self.request("GET", "calendar/month?year=2026&month=13", 400)

    def setUp(self):
        # Psycopg async connections require a selector loop on Windows.
        self.runner = asyncio.Runner(loop_factory=asyncio.SelectorEventLoop)
        self.addCleanup(self.runner.close)
        schema = "test_catalog_" + uuid4().hex
        identifier = sql.Identifier(schema)
        self.sql = psycopg.connect(TEST_DB_URL, autocommit=True)
        self.addCleanup(self.sql.close)
        self.sql.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        self.addCleanup(self.sql.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))
        self.sql.execute(sql.SQL("SET search_path TO {}").format(identifier))
        self.sql.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
        self.sql.execute(SCHEMA_SQL.with_name("expense_patch_requests.sql").read_text(encoding="utf-8"))
        self.user_id, self.other_id = [
            row[0] for row in self.sql.execute(
                "INSERT INTO users (wx_openid) VALUES ('user'), ('other') RETURNING id"
            )
        ]
        self.fallback_id = self.sql.execute(
            "SELECT id FROM categories WHERE is_fallback"
        ).fetchone()[0]

        engine = create_async_engine(
            TEST_DB_URL.replace("postgresql://", "postgresql+psycopg://", 1),
            connect_args={"options": f"-c search_path={schema}"},
        )
        self.addCleanup(lambda: self.runner.run(engine.dispose()))
        sessions = async_sessionmaker(engine)

        async def db():
            async with sessions() as session:
                yield session

        async def settings():
            return Settings(_env_file=None, jwt_secret=TEST_KEY)

        app.dependency_overrides[get_db_session] = db
        app.dependency_overrides[get_settings] = settings
        self.addCleanup(app.dependency_overrides.clear)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1/"
        )
        self.addCleanup(lambda: self.runner.run(self.client.aclose()))

    async def request(self, method, path, status=200, *, user_id=None, **kwargs):
        user_id = self.user_id if user_id is None else user_id
        token = issue_access_token(user_id, TEST_KEY)
        response = await self.client.request(
            method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs
        )
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def expense(self, category_id):
        return self.sql.execute(
            """
            INSERT INTO expenses (user_id, category_id, amount_cents, expense_date, expense_time)
            VALUES (%s, %s, 100, CURRENT_DATE, NOW()) RETURNING id
            """,
            (self.user_id, category_id),
        ).fetchone()[0]

    def test_categories_preserve_or_reassign_history(self):
        self.runner.run(self.check_categories())

    async def check_categories(self):
        original = await self.request("GET", "categories")
        self.assertEqual(len(original["data"]["items"]), 9)
        category = (await self.request(
            "POST", "categories", 201, json={"name": "  Pets  ", "sort_order": 1}
        ))["data"]
        item_id = category["id"]
        self.assertEqual(category["name"], "Pets")
        listed = (await self.request("GET", "categories"))["data"]["items"]
        self.assertEqual(listed[0]["id"], item_id)
        self.assertEqual(
            (await self.request("POST", "categories", 409, json={"name": "pets"}))["code"], 40901
        )
        self.assertEqual(
            (await self.request("POST", "categories", 409, json={"name": "餐饮"}))["code"], 40901
        )
        await self.request("PATCH", f"categories/{item_id}", 404, user_id=self.other_id, json={"name": "Other"})
        await self.request("DELETE", f"categories/{self.fallback_id}", 403)
        other = (await self.request("POST", "categories", 201, json={"name": "Books"}))["data"]["id"]
        await self.request("PATCH", f"categories/{other}", 409, json={"name": "PETS"})
        await self.request("PATCH", f"categories/{item_id}", json={"sort_order": 200})
        kept = self.expense(item_id)
        moved = self.expense(other)
        await self.request("DELETE", f"categories/{item_id}")
        await self.request("DELETE", f"categories/{other}?reassign_to_fallback=true")
        listed = (await self.request("GET", "categories"))["data"]["items"]
        self.assertEqual(len(listed), 9)
        rows = self.sql.execute("SELECT id, category_id FROM expenses ORDER BY id").fetchall()
        self.assertEqual(rows, [(kept, item_id), (moved, self.fallback_id)])
        await self.request("POST", "categories", 201, json={"name": "pets"})

    def test_tag_reuse_order_and_history(self):
        self.runner.run(self.check_tags())

    async def check_tags(self):
        requests = [
            self.request("POST", "tags", json={"name": "Coffee", "default_category_id": self.fallback_id}),
            self.request("POST", "tags", json={"name": " coffee ", "default_category_id": self.fallback_id}),
        ]
        first, second = [response["data"] for response in await asyncio.gather(*requests)]
        self.assertEqual(first["id"], second["id"])
        self.assertNotEqual(first["created"], second["created"])
        tag_id = first["id"]
        other = (await self.request("POST", "tags", json={"name": "Coffee%"}))["data"]["id"]
        await self.request("PATCH", f"tags/{other}", 409, json={"name": "coffee"})
        await self.request("DELETE", f"tags/{tag_id}", 404, user_id=self.other_id)
        foreign_category = (await self.request(
            "POST", "categories", 201, json={"name": "Other"}, user_id=self.other_id
        ))["data"]["id"]
        await self.request("PATCH", f"tags/{tag_id}", 404, json={"default_category_id": foreign_category})
        self.sql.execute("UPDATE tags SET usage_count = 9, last_used_at = NOW() WHERE id = %s", (other,))
        for sort in ("recent", "frequent"):
            listed = (await self.request("GET", f"tags?sort={sort}"))["data"]["items"]
            self.assertEqual([tag["id"] for tag in listed], [other, tag_id])
        listed = (await self.request("GET", f"tags?category_id={self.fallback_id}"))["data"]["items"]
        self.assertEqual([tag["id"] for tag in listed], [tag_id, other])
        matched = (await self.request("GET", "tags", params={"keyword": "%"}))["data"]["items"]
        self.assertEqual([tag["id"] for tag in matched], [other])
        updated = (await self.request(
            "PATCH", f"tags/{tag_id}", json={"default_category_id": None}
        ))["data"]
        self.assertIsNone(updated["default_category_id"])
        expense = self.expense(self.fallback_id)
        self.sql.execute(
            "INSERT INTO expense_tags (expense_id, tag_id) VALUES (%s, %s), (%s, %s)",
            (expense, tag_id, expense, other),
        )
        await self.request("DELETE", f"tags/{tag_id}")
        await self.request("DELETE", f"tags/{other}?remove_from_history=true")
        self.assertEqual(self.sql.execute("SELECT tag_id FROM expense_tags").fetchall(), [(tag_id,)])
        self.assertEqual((await self.request("GET", "tags"))["data"]["items"], [])
        self.assertEqual(self.sql.execute("SELECT count(*) FROM expenses").fetchone()[0], 1)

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
