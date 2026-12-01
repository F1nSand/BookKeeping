import asyncio
from uuid import uuid4

from app.core.security import issue_access_token

from .support import TEST_KEY, PostgreSQLCase


class LedgerApiTests(PostgreSQLCase):
    async def create_ledger(self):
        data = await self.request("POST", "ledgers", json={"name": "家庭"})
        self.assertEqual(data["data"]["role"], "admin")
        self.assertEqual(data["data"]["timezone"], "Asia/Shanghai")
        return data["data"]["id"]

    async def invite(self, ledger_id, **kwargs):
        return (await self.request("POST", f"ledgers/{ledger_id}/invites", json=kwargs))["data"]["code"]

    def test_invite_limit_and_membership_lifecycle(self):
        self.runner.run(self.check_invites())

    async def check_invites(self):
        ledger_id = await self.create_ledger()
        base = f"ledgers/{ledger_id}"
        third = self.sql.execute("INSERT INTO users(wx_openid) VALUES ('third') RETURNING id").fetchone()[0]
        code = await self.invite(ledger_id, max_uses=1)
        path = f"ledger-invites/{code}"
        preview = (await self.request("GET", path, user_id=self.other_id))["data"]
        self.assertEqual((preview["ledger_id"], preview["already_member"], preview["member_count"]), (ledger_id, False, 1))

        async def raw_join(user):
            return await self.client.post(path + "/join", headers={
                "Authorization": "Bearer " + issue_access_token(user, TEST_KEY),
            })

        responses = await asyncio.gather(raw_join(self.other_id), raw_join(third))
        self.assertEqual(sorted(response.status_code for response in responses), [200, 400])
        winner, loser = ((self.other_id, third) if responses[0].status_code == 200 else (third, self.other_id))
        self.assertEqual((await raw_join(loser)).json()["code"], 40002)
        self.assertEqual((await raw_join(winner)).status_code, 200)
        personal, shared = (await self.request("GET", "ledgers", user_id=winner))["data"]["items"]
        self.assertEqual((personal["kind"], shared["id"], shared["member_count"]), ("personal", ledger_id, 2))
        detail = (await self.request("GET", base, user_id=winner))["data"]
        self.assertEqual({row["user_id"] for row in detail["members"]}, {self.user_id, winner})
        self.assertEqual((await self.request("POST", base + "/leave", 409))["code"], 40902)
        self.assertEqual((await self.request(
            "PATCH", f"{base}/members/{self.user_id}", 409, json={"role": "member"},
        ))["code"], 40902)
        await self.request("DELETE", f"{base}/members/{winner}")
        rejected = await self.request(
            "POST", base + "/expenses/batch-sync", 403, user_id=winner, json={"items": [{}]},
        )
        self.assertEqual(rejected["code"], 40302)
        expired = await self.invite(ledger_id)
        self.sql.execute("UPDATE ledger_invites SET expires_at = now() - interval '1 second' WHERE code = %s", (expired,))
        invalid = await self.request("POST", f"ledger-invites/{expired}/join", 400, user_id=winner)
        self.assertEqual(invalid["code"], 40002)
        replacement = await self.invite(ledger_id)
        rejoined = await self.request("POST", f"ledger-invites/{replacement}/join", user_id=winner)
        self.assertEqual(rejoined["data"]["role"], "member")
        await self.request("POST", base + "/leave", user_id=winner)
        await self.request("POST", base + "/leave")
        self.assertEqual((await self.request(
            "GET", f"ledger-invites/{replacement}", 400, user_id=loser,
        ))["code"], 40002)

    def test_explicit_business_routes_keep_legacy_shapes(self):
        self.runner.run(self.check_business_routes())

    async def check_business_routes(self):
        ledger_id = await self.create_ledger()
        base = f"ledgers/{ledger_id}"
        code = await self.invite(ledger_id)
        await self.request("POST", f"ledger-invites/{code}/join", user_id=self.other_id)
        categories = (await self.request("GET", base + "/categories", user_id=self.other_id))["data"]["items"]
        self.assertEqual(len(categories), 9)
        fallback = next(row for row in categories if row["is_fallback"])
        self.assertEqual(fallback["name"], "其他")
        self.assertEqual((await self.request(
            "POST", base + "/categories", 403, user_id=self.other_id, json={"name": "预算"},
        ))["code"], 40301)
        tag = (await self.request(
            "POST", base + "/tags", user_id=self.other_id, json={"name": "指定"},
        ))["data"]
        self.assertEqual((await self.request(
            "PATCH", f"{base}/tags/{tag['id']}", 403, user_id=self.other_id, json={"name": "其他"},
        ))["code"], 40301)
        body = {
            "category_id": fallback["id"], "amount_cents": 600, "expense_date": "2026-11-30",
            "expense_time": "2026-11-30T12:00:00+08:00", "client_request_id": str(uuid4()),
            "tag_ids": [tag["id"]],
        }
        expense = (await self.request("POST", base + "/expenses", user_id=self.other_id, json=body))["data"]
        self.assertEqual(expense["created_by"], {"user_id": self.other_id, "nickname": ""})
        self.assertEqual(expense["version"], 1)
        path = f"{base}/expenses/{expense['id']}"
        self.assertEqual((await self.request("PATCH", path, 409, json={"amount_cents": 900}))["code"], 40901)
        patch_key = str(uuid4())
        changes = {"amount_cents": 800, "expected_version": 1, "client_request_id": patch_key}
        updated = (await self.request("PATCH", path, json=changes))["data"]
        self.assertEqual(updated["version"], 2)
        replay = (await self.request("PATCH", path, json=changes))["data"]
        self.assertEqual(replay, updated)

        page = await self.request("GET", f"{base}/expenses?created_by_user_id={self.other_id}")
        self.assertEqual(page["data"]["items"], [updated])
        query = "start_date=2026-11-30&end_date=2026-11-30"
        stats = (await self.request("GET", f"{base}/statistics/overview?{query}"))["data"]
        self.assertEqual(stats["member_breakdown"], [{
            "user_id": self.other_id, "nickname": "", "amount_cents": 800, "count": 1, "ratio": 1,
        }])
        excluded = (await self.request(
            "GET", f"{base}/statistics/overview?{query}&exclude_tag_ids={tag['id']}",
        ))["data"]
        self.assertEqual(excluded["member_breakdown"], [])
        detail = (await self.request("GET", f"{base}/statistics/tags/{tag['id']}?{query}"))["data"]
        self.assertEqual(detail["items"], [updated])
        await self.request("GET", f"{base}/calendar/month?year=2026&month=11")
        await self.request("POST", base + "/leave", user_id=self.other_id)
        self.assertEqual((await self.request(
            "GET", f"{base}/statistics/overview?{query}",
        ))["data"]["member_breakdown"], stats["member_breakdown"])

        personal_id = (await self.request("GET", "ledgers"))["data"]["items"][0]["id"]
        legacy = (await self.request("POST", "expenses", json={**body, "tag_ids": []}))["data"]
        self.assertNotIn("created_by", legacy)
        self.assertNotIn("version", legacy)
        personal = (await self.request("GET", f"ledgers/{personal_id}/statistics/overview?{query}"))["data"]
        self.assertEqual(personal["member_breakdown"], [])
        self.assertNotIn("member_breakdown", (await self.request("GET", f"statistics/overview?{query}"))["data"])

    def test_simultaneous_patches_are_version_checked(self):
        self.runner.run(self.check_simultaneous_patches())

    async def check_simultaneous_patches(self):
        ledger_id = await self.create_ledger()
        code = await self.invite(ledger_id)
        await self.request("POST", f"ledger-invites/{code}/join", user_id=self.other_id)
        base = f"ledgers/{ledger_id}/expenses"
        expense = (await self.request("POST", base, json={
            "category_id": self.fallback_id, "amount_cents": 600, "expense_date": "2026-11-30",
            "expense_time": "2026-11-30T12:00:00+08:00", "client_request_id": str(uuid4()),
        }))["data"]

        async def patch(actor, cents):
            return await self.client.patch(
                f"{base}/{expense['id']}",
                headers={"Authorization": "Bearer " + issue_access_token(actor, TEST_KEY)},
                json={"amount_cents": cents, "expected_version": expense["version"], "client_request_id": str(uuid4())},
            )

        first, second = await asyncio.gather(patch(self.user_id, 100), patch(self.other_id, 200))
        winner, loser = sorted((first, second), key=lambda result: result.status_code)
        self.assertEqual((winner.status_code, loser.status_code, loser.json()["code"]), (200, 409, 40901))
        self.assertEqual(winner.json()["data"]["version"], 2)
        self.assertEqual(winner.json()["data"]["created_by"]["user_id"], self.user_id)
