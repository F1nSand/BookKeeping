import socket
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import jwt
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import wechat_client
from app.core.config import Settings, get_settings
from app.core.security import issue_access_token
from app.db.session import get_db_session
from app.main import create_app
from app.services.auth_service import _connection_causes

TEST_KEY = "unit-test-signing-key-with-32-bytes"
USER = {
    "id": 42, "nickname": "", "timezone": "Asia/Shanghai", "avatar_url": "",
    "created_at": datetime(2026, 11, 30, tzinfo=UTC),
}


def test_connection_causes_exclude_sensitive_error_text():
    dns_error = socket.gaierror(-2, "sensitive diagnostic text")
    error = httpx.ConnectError("sensitive request URL")
    error.__cause__ = dns_error
    assert _connection_causes(error) == [{"type": "gaierror", "errno": -2}]


class AuthApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = MagicMock()
        self.app = create_app()
        settings = Settings.model_validate({"wx_appid": "app", "wx_secret": "secret", "jwt_secret": TEST_KEY})

        async def override_db():
            yield self.db

        self.app.dependency_overrides[get_db_session] = override_db
        async def override_settings():
            return settings

        self.app.dependency_overrides[get_settings] = override_settings
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        self.headers = {"Authorization": f"Bearer {issue_access_token(42, TEST_KEY)}"}

    async def login(self, payload):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
        async with httpx.AsyncClient(transport=transport) as provider:
            async def override_provider():
                return provider

            self.app.dependency_overrides[wechat_client] = override_provider
            return await self.client.post("/api/v1/auth/wx-login", json={"code": "example"})

    async def test_first_login_seeds_tags(self):
        with patch("app.repositories.users.create_login_user", return_value=USER) as create, patch(
            "app.repositories.users.seed_tags",
        ) as seed:
            response = await self.login({"openid": "example", "session_key": "private"})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["data"]
        self.assertTrue(result["is_new_user"])
        self.assertEqual(result["expires_in"], 604800)
        self.assertEqual(jwt.decode(result["access_token"], TEST_KEY, algorithms=["HS256"])["sub"], "42")
        self.assertNotIn("private", response.text)
        self.db.begin.assert_called_once()
        create.assert_awaited_once_with(self.db, "example", None)
        seed.assert_awaited_once_with(self.db, 42)

    async def test_repeat_or_deleted_login(self):
        with patch("app.repositories.users.create_login_user", return_value=None), patch(
            "app.repositories.users.active_login_user", side_effect=[USER, None],
        ), patch("app.repositories.users.seed_tags") as seed:
            active = await self.login({"openid": "example"})
            deleted = await self.login({"openid": "example"})
        self.assertEqual(active.status_code, 200)
        self.assertFalse(active.json()["data"]["is_new_user"])
        self.assertEqual((deleted.status_code, deleted.json()["code"]), (403, 40301))
        seed.assert_not_awaited()

    async def test_wechat_rejects_reused_code(self):
        response = await self.login({"errcode": 40163})
        self.assertEqual((response.status_code, response.json()["code"]), (400, 40001))
        self.db.begin.assert_not_called()

    async def test_wechat_upstream_rejection_logs_only_diagnostic_fields(self):
        with self.assertLogs("app.services.auth_service", level="WARNING") as logs:
            response = await self.login({"errcode": 40125, "errmsg": "sensitive upstream details"})
        self.assertEqual((response.status_code, response.json()["code"]), (500, 50000))
        record = logs.records[0]
        self.assertEqual(record.wechat_errcode, 40125)
        self.assertEqual(record.request_id, response.json()["request_id"])
        self.assertNotIn("sensitive upstream details", str(record.__dict__))
        self.db.begin.assert_not_called()

    async def test_seed_error_exits_transaction_without_token(self):
        with patch("app.repositories.users.create_login_user", return_value=USER), patch(
            "app.repositories.users.seed_tags", side_effect=SQLAlchemyError("seed failed"),
        ):
            response = await self.login({"openid": "example"})
        self.assertEqual((response.status_code, response.json()["code"]), (500, 50000))
        self.assertIs(self.db.begin.return_value.__aexit__.await_args.args[0], SQLAlchemyError)
        self.assertIsNone(response.json()["data"])

    async def test_profile_read_and_partial_update(self):
        with patch("app.services.user_service.get_profile", new_callable=AsyncMock, return_value=USER), patch(
            "app.services.user_service.write_profile", return_value={**USER, "nickname": "新昵称"},
        ) as write:
            read = await self.client.get("/api/v1/users/me", headers=self.headers)
            response = await self.client.patch(
                "/api/v1/users/me", json={"nickname": "新昵称", "id": 123}, headers=self.headers,
            )
        self.assertEqual(read.json()["data"]["id"], 42)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["nickname"], "新昵称")
        self.assertEqual(write.await_args.args[1], 42)
        self.assertEqual(write.await_args.args[2].model_dump(exclude_unset=True), {"nickname": "新昵称"})

    async def test_invalid_profile_updates(self):
        for update in ({"timezone": "Invalid/Zone"}, {"nickname": None}):
            response = await self.client.patch("/api/v1/users/me", json=update, headers=self.headers)
            self.assertEqual((response.status_code, response.json()["code"]), (400, 40001))
        self.db.begin.assert_not_called()

    async def test_invalid_tokens_never_query_users(self):
        expired = jwt.encode(
            {"sub": "42", "iat": datetime.now(UTC) - timedelta(hours=2),
             "exp": datetime.now(UTC) - timedelta(hours=1)},
            TEST_KEY, algorithm="HS256",
        )
        with patch("app.services.user_service.get_profile") as read:
            for headers in ({}, {"Authorization": "Bearer invalid"}, {"Authorization": f"Bearer {expired}"}):
                response = await self.client.get("/api/v1/users/me", headers=headers)
                self.assertEqual((response.status_code, response.json()["code"]), (401, 40101))
                self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
            read.assert_not_awaited()
