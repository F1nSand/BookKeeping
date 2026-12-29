import unittest
from unittest.mock import patch

import httpx

from app.core.config import Settings, get_settings
from app.main import create_app


class RateLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_limit_and_reset(self):
        app = create_app()
        settings = Settings.model_validate({"env": "test", "db_url": None, "login_rate_limit": 1})

        async def test_settings():
            return settings

        app.dependency_overrides[get_settings] = test_settings
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            with patch("app.core.rate_limit.monotonic", side_effect=[0.0, 10.0, 60.0]):
                first = await client.post("/api/v1/auth/wx-login", json={"code": "test"})
                blocked = await client.post("/api/v1/auth/wx-login", json={"code": "test"})
                reset = await client.post("/api/v1/auth/wx-login", json={"code": "test"})
        self.assertEqual(first.status_code, 500)  # Missing DB after the admission check.
        self.assertEqual((blocked.status_code, blocked.json()["code"]), (429, 42901))
        self.assertEqual(reset.status_code, 500)

    def test_production_proxy_validation(self):
        base = {
            "env": "production", "db_url": "postgresql+psycopg://localhost/ledger",
            "db_ssl_mode": "verify_identity", "db_ssl_ca": "ca.pem",
            "wx_appid": "test", "wx_secret": "secret", "jwt_secret": "z" * 32, "login_rate_limit": 1,
        }
        for proxy in ("", "*", "0.0.0.0/0"):
            with self.assertRaises(RuntimeError):
                Settings.model_validate({**base, "forwarded_allow_ips": proxy}).validate_startup()
        Settings.model_validate({**base, "forwarded_allow_ips": "172.18.0.1"}).validate_startup()
