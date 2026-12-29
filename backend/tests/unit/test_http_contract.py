import json
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app.core.config import Settings
from app.main import create_app

BASELINE = Path(__file__).resolve().parents[1] / "fixtures" / "openapi-v1.json"


class HttpContractTests(unittest.IsolatedAsyncioTestCase):
    def test_v1_openapi(self):
        before = json.loads(BASELINE.read_text(encoding="utf-8"))
        spec = create_app().openapi()
        self.assertEqual(
            {
                path: item for path, item in spec["paths"].items()
                if path != "/api/v1/health/ready"
                and not path.startswith(("/api/v1/ledgers", "/api/v1/ledger-invites/", "/api/v1/api-tokens"))
            },
            before["paths"],
        )
        schemas = spec["components"]["schemas"]
        self.assertEqual({name: schemas[name] for name in before["components"]["schemas"]}, before["components"]["schemas"])
        self.assertEqual(spec["components"]["securitySchemes"], before["components"]["securitySchemes"])

    async def test_request_id_and_fallback(self):
        settings = Settings.model_validate({"env": "test", "db_url": None})
        with patch("app.main.get_settings", return_value=settings):
            app = create_app()

            @app.get("/test-error")
            async def fail():
                raise ValueError("secret-test-marker")

            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
            ) as client:
                for path, status in (
                    ("/api/v1/health", 200), ("/api/v1/health/ready", 503),
                    ("/unknown", 404), ("/test-error", 500),
                ):
                    response = await client.get(path, headers={"X-Request-ID": "test-request"})
                    self.assertEqual(response.status_code, status)
                    self.assertEqual(response.headers["x-request-id"], "test-request")
                    self.assertEqual(response.json()["request_id"], "test-request")
                    self.assertNotIn("secret-test-marker", response.text)
                response = await client.post("/api/v1/health")
                self.assertEqual(response.status_code, 405)
                self.assertIn("GET", response.headers["Allow"])
                self.assertEqual(response.json()["request_id"], response.headers["x-request-id"])
