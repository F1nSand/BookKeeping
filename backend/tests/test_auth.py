import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import jwt
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.core.security import issue_access_token
from app.db.session import get_db_session
from app.main import app

TEST_KEY = "unit-test-signing-key-with-32-bytes"
USER = {
    "id": 42,
    "nickname": "",
    "timezone": "Asia/Shanghai",
    "avatar_url": "",
    "created_at": datetime(2026, 11, 30, tzinfo=UTC),
}


def rows(row):
    result = MagicMock()
    result.mappings.return_value.one_or_none.return_value = row
    return result


class AuthApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = MagicMock()
        self.db.execute = AsyncMock()
        self.settings = Settings(
            _env_file=None, wx_appid="app", wx_secret="secret", jwt_secret=TEST_KEY
        )

        async def override_db():
            yield self.db

        async def override_settings():
            return self.settings

        app.dependency_overrides[get_db_session] = override_db
        app.dependency_overrides[get_settings] = override_settings
        self.addCleanup(app.dependency_overrides.clear)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)
        self.headers = {"Authorization": f"Bearer {issue_access_token(42, TEST_KEY)}"}

    async def login(self, wechat_payload):
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json=wechat_payload)
        )
        provider = httpx.AsyncClient(transport=transport)
        with patch("app.services.auth_service.httpx.AsyncClient", return_value=provider):
            return await self.client.post("/api/v1/auth/wx-login", json={"code": "example"})

    async def test_first_login_seeds_tags(self):
        self.db.execute.side_effect = [rows(USER), rows(None)]
        response = await self.login({"openid": "example", "session_key": "private"})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["data"]
        self.assertTrue(result["is_new_user"])
        self.assertEqual(result["expires_in"], 604800)
        self.assertEqual(jwt.decode(result["access_token"], TEST_KEY, algorithms=["HS256"])["sub"], "42")
        self.assertNotIn("private", response.text)
        self.db.begin.assert_called_once()
        calls = self.db.execute.await_args_list
        self.assertIn("ON CONFLICT (wx_openid) DO NOTHING", str(calls[0].args[0]))
        self.assertIn("FROM system_tag_templates", str(calls[1].args[0]))
        self.assertEqual(calls[1].args[1], {"user_id": 42})

    async def test_repeat_login_reuses_user(self):
        self.db.execute.side_effect = [rows(None), rows(USER)]
        response = await self.login({"openid": "example"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["data"]["is_new_user"])
        self.assertIn("deleted_at IS NULL", str(self.db.execute.await_args.args[0]))

    async def test_deleted_user_cannot_sign_in(self):
        self.db.execute.side_effect = [rows(None), rows(None)]
        response = await self.login({"openid": "example"})
        self.assertEqual((response.status_code, response.json()["code"]), (403, 40301))

    async def test_wechat_rejects_reused_code(self):
        response = await self.login({"errcode": 40163})
        self.assertEqual((response.status_code, response.json()["code"]), (400, 40001))
        self.db.execute.assert_not_awaited()

    async def test_seed_error_exits_transaction_without_token(self):
        self.db.execute.side_effect = [rows(USER), SQLAlchemyError("seed failed")]
        response = await self.login({"openid": "example"})
        self.assertEqual((response.status_code, response.json()["code"]), (500, 50000))
        exit_args = self.db.begin.return_value.__aexit__.await_args.args
        self.assertIs(exit_args[0], SQLAlchemyError)
        self.assertIsNone(response.json()["data"])

    async def test_profile_read_and_partial_update(self):
        self.db.execute.side_effect = [rows(USER), rows({**USER, "nickname": "新昵称"})]
        read = await self.client.get("/api/v1/users/me", headers=self.headers)
        self.assertEqual(read.status_code, 200)
        self.assertEqual(read.json()["data"]["id"], 42)
        response = await self.client.patch(
            "/api/v1/users/me", json={"nickname": "新昵称", "id": 123}, headers=self.headers
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["nickname"], "新昵称")
        self.assertEqual(self.db.execute.await_args.args[1], {
            "user_id": 42, "nickname": "新昵称", "avatar_url": None, "timezone": None,
        })

    async def test_invalid_profile_updates(self):
        for update in ({"timezone": "Invalid/Zone"}, {"nickname": None}):
            response = await self.client.patch(
                "/api/v1/users/me", json=update, headers=self.headers
            )
            self.assertEqual((response.status_code, response.json()["code"]), (400, 40001))
        self.db.execute.assert_not_awaited()

    async def test_invalid_tokens_never_query_users(self):
        expired = jwt.encode(
            {"sub": "42", "iat": datetime.now(UTC) - timedelta(hours=2),
             "exp": datetime.now(UTC) - timedelta(hours=1)},
            TEST_KEY,
            algorithm="HS256",
        )
        for headers in ({}, {"Authorization": "Bearer invalid"}, {"Authorization": f"Bearer {expired}"}):
            response = await self.client.get("/api/v1/users/me", headers=headers)
            self.assertEqual((response.status_code, response.json()["code"]), (401, 40101))
            self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
        self.db.execute.assert_not_awaited()
