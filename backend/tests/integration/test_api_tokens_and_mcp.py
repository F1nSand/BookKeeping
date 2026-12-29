import json
from uuid import uuid4

import httpx

from .support import PostgresCase

MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


class ApiTokensAndMcpIntegrationTests(PostgresCase):
    def setUp(self):
        super().setUp()
        self.app.state.sessions = self.sessions
        self.mcp_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test",
        )
        self.addCleanup(lambda: self.runner.run(self.mcp_client.aclose()))

    async def mcp_call(self, pat: str, tool_name: str, arguments: dict | None = None, *, expect_error: bool = False):
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments or {}},
        }
        response = await self.mcp_client.post(
            "/mcp",
            json=payload,
            headers={**MCP_HEADERS, "Authorization": f"Bearer {pat}"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["result"]
        if expect_error:
            self.assertTrue(result.get("isError"), result)
            return result
        self.assertFalse(result.get("isError"), result)
        if "structuredContent" in result and isinstance(result["structuredContent"], dict):
            return result["structuredContent"]
        return json.loads(result["content"][0]["text"])

    def test_pat_lifecycle_and_mcp_accounting_workflow(self):
        async def scenario():
            # 1) Create a shared ledger
            shared = (await self.request("POST", "ledgers", json={"name": "家庭共享账本"}))["data"]
            personal_id = self.personal(self.user_id)

            # 2) Create read/write PAT bound to the shared ledger
            created = (await self.request("POST", "api-tokens", status=201, json={
                "name": "OpenClaw",
                "scopes": ["read", "write"],
                "default_ledger_id": shared["id"],
                "expires_in_days": 30,
            }))["data"]
            pat = created["token"]
            self.assertTrue(pat.startswith("qb_pat_"))
            self.assertEqual(created["default_ledger_id"], shared["id"])
            self.assertEqual(created["default_ledger_name"], "家庭共享账本")

            # Listing never returns plaintext token
            listed = (await self.request("GET", "api-tokens"))["data"]["items"]
            self.assertEqual(len(listed), 1)
            self.assertNotIn("token", listed[0])

            # PAT cannot access REST token management endpoints (JWT only)
            pat_rest = await self.client.get("api-tokens", headers={"Authorization": f"Bearer {pat}"})
            self.assertEqual(pat_rest.status_code, 401)

            # 3) list_ledgers identifies bound shared ledger as default
            ledgers_res = await self.mcp_call(pat, "list_ledgers")
            self.assertEqual(ledgers_res["default_ledger_id"], shared["id"])

            # 4) create_expense defaults to bound shared ledger, idempotent on retry
            req_id = str(uuid4())
            created_exp = await self.mcp_call(pat, "create_expense", {
                "amount_yuan": "28.88",
                "category_name": "餐饮",
                "tags": ["水果", "外卖"],
                "note": "晚饭买水果",
                "expense_time": "2026-12-28 19:30",
                "client_request_id": req_id,
            })
            self.assertEqual(created_exp["ledger"]["id"], shared["id"])
            self.assertEqual(created_exp["expense"]["amount_cents"], 2888)
            self.assertEqual(created_exp["expense"]["source"], "mcp")
            self.assertEqual(created_exp["day_summary"]["total_yuan"], "28.88")

            replay_exp = await self.mcp_call(pat, "create_expense", {
                "amount_yuan": "28.88",
                "category_name": "餐饮",
                "tags": ["水果", "外卖"],
                "note": "晚饭买水果",
                "expense_time": "2026-12-28 19:30",
                "client_request_id": req_id,
            })
            self.assertEqual(replay_exp["expense"]["id"], created_exp["expense"]["id"])

            # 5) Explicit ledger='personal' writes to personal ledger in one call
            personal_exp = await self.mcp_call(pat, "create_expense", {
                "amount_yuan": "15.00",
                "category_name": "交通",
                "tags": ["地铁"],
                "note": "通勤地铁",
                "expense_time": "2026-12-28 08:30",
                "ledger": "personal",
            })
            self.assertEqual(personal_exp["ledger"]["id"], personal_id)
            self.assertEqual(personal_exp["ledger"]["kind"], "personal")

            # 6) query_expenses supports keyword and tag exclusion
            found = await self.mcp_call(pat, "query_expenses", {
                "start_date": "2026-12-01",
                "end_date": "2026-12-31",
                "keyword": "水果",
            })
            self.assertEqual(found["total_count"], 1)
            self.assertEqual(found["items"][0]["id"], created_exp["expense"]["id"])

            for literal in ("%", "_"):
                matches = await self.mcp_call(pat, "query_expenses", {
                    "start_date": "2026-12-01", "end_date": "2026-12-31", "keyword": literal,
                })
                self.assertEqual(matches["total_count"], 0)

            # Nonexistent include tag returns 0 items instead of ignoring filter
            missing_tag = await self.mcp_call(pat, "query_expenses", {
                "include_tags": ["不存在的标签"],
            })
            self.assertEqual(missing_tag["total_count"], 0)

            # 7) get_expense_statistics computes exclusion totals
            stats = await self.mcp_call(pat, "get_expense_statistics", {
                "start_date": "2026-12-01",
                "end_date": "2026-12-31",
                "exclude_tags": ["水果"],
            })
            self.assertEqual(stats["summary"]["raw_total_yuan"], "28.88")
            self.assertEqual(stats["summary"]["excluded_total_yuan"], "28.88")
            self.assertEqual(stats["summary"]["net_total_yuan"], "0.00")

            # 8) update_expense requires expected_version on shared ledger
            await self.mcp_call(pat, "update_expense", {
                "expense_id": created_exp["expense"]["id"],
                "amount_yuan": "25.00",
            }, expect_error=True)

            updated_exp = await self.mcp_call(pat, "update_expense", {
                "expense_id": created_exp["expense"]["id"],
                "amount_yuan": "25.00",
                "expected_version": created_exp["expense"]["version"],
            })
            self.assertEqual(updated_exp["expense"]["amount_yuan"], "25.00")

            # 9) Switch default ledger via PATCH without rotating PAT
            patched = (await self.request("PATCH", f"api-tokens/{created['id']}", json={
                "default_ledger_id": personal_id,
            }))["data"]
            self.assertEqual(patched["default_ledger_id"], personal_id)
            personal_today = await self.mcp_call(pat, "get_today_expenses", {"day": "2026-12-28"})
            self.assertEqual(personal_today["ledger"]["id"], personal_id)
            self.assertEqual(personal_today["total_yuan"], "15.00")

            # A recently used PAT must not incur another write on every request.
            touched = self.sql.execute("SELECT last_used_at FROM api_tokens WHERE id=%s", (created["id"],)).fetchone()
            self.assertIsNotNone(touched[0])
            await self.mcp_call(pat, "list_ledgers")
            self.assertEqual(self.sql.execute(
                "SELECT last_used_at FROM api_tokens WHERE id=%s", (created["id"],)
            ).fetchone(), touched)
            self.sql.execute("UPDATE api_tokens SET last_used_at=now()-interval '6 minutes' WHERE id=%s",
                             (created["id"],))
            await self.mcp_call(pat, "list_ledgers")
            self.assertGreater(self.sql.execute(
                "SELECT last_used_at FROM api_tokens WHERE id=%s", (created["id"],)
            ).fetchone()[0], touched[0])

            # 10) Read-only PAT cannot create_expense
            ro = (await self.request("POST", "api-tokens", status=201, json={
                "name": "ReadOnlyBot",
                "scopes": ["read"],
            }))["data"]
            await self.mcp_call(ro["token"], "get_categories")
            await self.mcp_call(ro["token"], "create_expense", {
                "amount_yuan": "10", "category_name": "餐饮",
            }, expect_error=True)

            self.sql.execute("UPDATE api_tokens SET expires_at=now()-interval '1 second' WHERE id=%s", (ro["id"],))
            expired = await self.mcp_client.post(
                "/mcp", json={"jsonrpc": "2.0", "id": 8, "method": "tools/list", "params": {}},
                headers={**MCP_HEADERS, "Authorization": f"Bearer {ro['token']}"},
            )
            self.assertEqual(expired.status_code, 401)

            # 11) Revoking PAT blocks MCP immediately
            await self.request("DELETE", f"api-tokens/{created['id']}")
            revoked_resp = await self.mcp_client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 9, "method": "tools/list", "params": {}},
                headers={**MCP_HEADERS, "Authorization": f"Bearer {pat}"},
            )
            self.assertEqual(revoked_resp.status_code, 401)

        self.runner.run(scenario())
