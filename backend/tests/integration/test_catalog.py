import asyncio

from .support import PostgresCase


class CatalogTests(PostgresCase):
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
            "INSERT INTO expense_tags (ledger_id, expense_id, tag_id) VALUES (%s, %s, %s), (%s, %s, %s)",
            (self.personal(self.user_id), expense, tag_id, self.personal(self.user_id), expense, other),
        )
        await self.request("DELETE", f"tags/{tag_id}")
        await self.request("DELETE", f"tags/{other}?remove_from_history=true")
        self.assertEqual(self.sql.execute("SELECT tag_id FROM expense_tags").fetchall(), [(tag_id,)])
        self.assertEqual((await self.request("GET", "tags"))["data"]["items"], [])
        self.assertEqual(self.sql.execute("SELECT count(*) FROM expenses").fetchone()[0], 1)
