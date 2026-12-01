import asyncio

import httpx

from app.api.deps import wechat_client

from .support import PostgreSQLCase


class LoginTests(PostgreSQLCase):
    def test_concurrent_login_creates_one_personal_ledger_and_seeds_once(self):
        self.runner.run(self.check_login())

    async def check_login(self):
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"openid": "first-login"}))
        async with httpx.AsyncClient(transport=transport) as provider:
            async def override():
                return provider

            self.app.dependency_overrides[wechat_client] = override
            results = await asyncio.gather(*(
                self.request("POST", "auth/wx-login", json={"code": "test"}) for _ in range(2)
            ))
        payloads = [response["data"] for response in results]
        self.assertEqual(sum(result["is_new_user"] for result in payloads), 1)
        self.assertEqual(payloads[0]["user"]["id"], payloads[1]["user"]["id"])
        user_id = payloads[0]["user"]["id"]
        ledger = self.sql.execute(
            "SELECT id FROM ledgers WHERE personal_owner_user_id = %s", (user_id,),
        ).fetchone()[0]
        self.assertEqual(self.sql.execute(
            "SELECT count(*) FROM tags WHERE ledger_id = %s", (ledger,),
        ).fetchone()[0], 17)
