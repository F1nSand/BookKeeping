from uuid import uuid4

from .support import PostgreSQLCase


class StatisticsTests(PostgreSQLCase):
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

        await self.request("DELETE", f"tags/{ids['午餐']}")
        historical = (await self.request("GET", f"statistics/tags/{ids['午餐']}?{params}"))["data"]
        self.assertEqual([item["id"] for item in historical["items"]], [kept["id"]])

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
