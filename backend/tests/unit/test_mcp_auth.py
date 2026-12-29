import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import httpx

from app.core.config import Settings
from app.core.principal import Principal
from app.core.security import issue_access_token
from app.main import create_app
from app.repositories.api_tokens import AuthenticatedPat
from app.services.api_token_service import generate_pat

MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}

INIT_PAYLOAD = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "unit-test", "version": "1.0.0"},
    },
}

LIST_TOOLS_PAYLOAD = {
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/list",
    "params": {},
}


class _DummySessionFactory:
    @asynccontextmanager
    async def __call__(self):
        yield object()


class McpAuthAndTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_missing_and_non_pat_tokens(self):
        settings = Settings.model_validate({"env": "test", "db_url": None, "mcp_enabled": True})
        with patch("app.main.get_settings", return_value=settings):
            app = create_app()
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
            ) as client:
                no_auth = await client.post("/mcp", json=INIT_PAYLOAD, headers=MCP_HEADERS)
                self.assertEqual(no_auth.status_code, 401)
                self.assertIn("Bearer", no_auth.headers["www-authenticate"])

                jwt_token = issue_access_token(1, "a" * 32)
                with_jwt = await client.post(
                    "/mcp", json=INIT_PAYLOAD,
                    headers={**MCP_HEADERS, "Authorization": f"Bearer {jwt_token}"},
                )
                self.assertEqual(with_jwt.status_code, 401)

    async def test_streamable_http_without_redirect_and_delete_flag(self):
        raw_pat, _, _ = generate_pat()
        auth = AuthenticatedPat(token_id=7, principal=Principal(user_id=1, source="mcp"), default_ledger_id=None)

        for allow_delete in (False, True):
            settings = Settings.model_validate({
                "env": "test", "db_url": None, "mcp_enabled": True,
                "mcp_allow_delete": allow_delete, "mcp_rate_limit": 0,
            })
            with (
                patch("app.main.get_settings", return_value=settings),
                patch("app.mcp.auth.api_token_service.authenticate_pat", new=AsyncMock(return_value=auth)),
            ):
                app = create_app()
                async with app.router.lifespan_context(app):
                    app.state.sessions = _DummySessionFactory()
                    async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app), base_url="http://test", follow_redirects=False,
                    ) as client:
                        headers = {**MCP_HEADERS, "Authorization": f"Bearer {raw_pat}"}
                        for endpoint in ("/mcp", "/mcp/"):
                            init_resp = await client.post(endpoint, json=INIT_PAYLOAD, headers=headers)
                            self.assertEqual(init_resp.status_code, 200, init_resp.text)
                            self.assertIn("result", init_resp.json())

                        tools_resp = await client.post("/mcp", json=LIST_TOOLS_PAYLOAD, headers=headers)
                        self.assertEqual(tools_resp.status_code, 200, tools_resp.text)
                        tool_names = {tool["name"] for tool in tools_resp.json()["result"]["tools"]}
                        self.assertIn("create_expense", tool_names)
                        self.assertIn("list_ledgers", tool_names)
                        self.assertIn("get_expense_statistics", tool_names)
                        if allow_delete:
                            self.assertIn("delete_expense", tool_names)
                            self.assertIn("restore_expense", tool_names)
                        else:
                            self.assertNotIn("delete_expense", tool_names)
                            self.assertNotIn("restore_expense", tool_names)

    async def test_rate_limit_blocks_excess_requests(self):
        raw_pat, _, _ = generate_pat()
        auth = AuthenticatedPat(token_id=9, principal=Principal(user_id=1, source="mcp"), default_ledger_id=None)
        settings = Settings.model_validate({
            "env": "test", "db_url": None, "mcp_enabled": True, "mcp_rate_limit": 2,
        })
        with (
            patch("app.main.get_settings", return_value=settings),
            patch("app.mcp.auth.api_token_service.authenticate_pat", new=AsyncMock(return_value=auth)),
        ):
            app = create_app()
            async with app.router.lifespan_context(app):
                app.state.sessions = _DummySessionFactory()
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test",
                ) as client:
                    headers = {**MCP_HEADERS, "Authorization": f"Bearer {raw_pat}"}
                    self.assertEqual((await client.post("/mcp", json=INIT_PAYLOAD, headers=headers)).status_code, 200)
                    self.assertEqual((await client.post("/mcp", json=LIST_TOOLS_PAYLOAD, headers=headers)).status_code, 200)
                    third = await client.post("/mcp", json=LIST_TOOLS_PAYLOAD, headers=headers)
                    self.assertEqual(third.status_code, 429)
                    self.assertEqual(third.json()["code"], 42901)

    async def test_mcp_disabled_returns_404(self):
        settings = Settings.model_validate({"env": "test", "db_url": None, "mcp_enabled": False})
        with patch("app.main.get_settings", return_value=settings):
            app = create_app()
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
            ) as client:
                resp = await client.post("/mcp", json=INIT_PAYLOAD, headers=MCP_HEADERS)
                self.assertEqual(resp.status_code, 404)
