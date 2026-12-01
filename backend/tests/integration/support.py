import asyncio
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import psycopg
from alembic.config import Config
from psycopg import sql
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from alembic import command
from app.core.config import Settings, get_settings
from app.core.security import issue_access_token
from app.db.session import get_db_session
from app.main import create_app

TEST_DB_URL = os.getenv("TEST_DB_URL")
TEST_KEY = "catalog-integration-test-signing-key"
BACKEND = Path(__file__).resolve().parents[2]


@unittest.skipUnless(TEST_DB_URL, "Set TEST_DB_URL to run PostgreSQL integration tests")
class PostgreSQLCase(unittest.TestCase):
    def migrate(self, schema, revision="head", *, stamp=False):
        url = TEST_DB_URL.replace("postgresql://", "postgresql+psycopg://", 1)
        engine = create_engine(url, connect_args={"options": f"-c search_path={schema}"})
        try:
            config = Config(str(BACKEND / "alembic.ini"))
            with engine.connect() as connection:
                config.attributes["connection"] = connection
                (command.stamp if stamp else command.upgrade)(config, revision)
        finally:
            engine.dispose()

    def setUp(self):
        # Psycopg async connections require a selector loop on Windows.
        self.runner = asyncio.Runner(loop_factory=asyncio.SelectorEventLoop)
        self.addCleanup(self.runner.close)
        schema = "test_catalog_" + uuid4().hex
        identifier = sql.Identifier(schema)
        self.sql = psycopg.connect(TEST_DB_URL, autocommit=True)
        self.addCleanup(self.sql.close)
        self.sql.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        self.addCleanup(self.sql.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))
        self.sql.execute(sql.SQL("SET search_path TO {}").format(identifier))
        self.migrate(schema)
        self.user_id, self.other_id = [
            row[0] for row in self.sql.execute(
                "INSERT INTO users (wx_openid) VALUES ('user'), ('other') RETURNING id"
            )
        ]
        self.fallback_id = self.sql.execute(
            "SELECT id FROM categories WHERE is_fallback"
        ).fetchone()[0]

        engine = create_async_engine(
            TEST_DB_URL.replace("postgresql://", "postgresql+psycopg://", 1),
            connect_args={"options": f"-c search_path={schema}"},
        )
        self.addCleanup(lambda: self.runner.run(engine.dispose()))
        sessions = self.sessions = async_sessionmaker(engine)
        self.app = create_app()
        self.lifespan = self.app.router.lifespan_context(self.app)
        with patch('app.main.get_settings', return_value=Settings.model_validate({'env': 'test', 'db_url': None})):
            self.runner.run(self.lifespan.__aenter__())
        self.addCleanup(lambda: self.runner.run(self.lifespan.__aexit__(None, None, None)))

        async def db():
            async with sessions() as session:
                yield session

        async def settings():
            return Settings.model_validate({
                "env": "test", "db_url": None, "jwt_secret": TEST_KEY,
                "wx_appid": "test-app", "wx_secret": "test-secret", "login_rate_limit": 0,
            })

        self.app.dependency_overrides[get_db_session] = db
        self.app.dependency_overrides[get_settings] = settings
        self.addCleanup(self.app.dependency_overrides.clear)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test/api/v1/"
        )
        self.addCleanup(lambda: self.runner.run(self.client.aclose()))

    async def request(self, method, path, status=200, *, user_id=None, **kwargs):
        user_id = self.user_id if user_id is None else user_id
        token = issue_access_token(user_id, TEST_KEY)
        response = await self.client.request(
            method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs
        )
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def expense(self, category_id):
        return self.sql.execute(
            """
            INSERT INTO expenses (user_id, category_id, amount_cents, expense_date, expense_time)
            VALUES (%s, %s, 100, CURRENT_DATE, NOW()) RETURNING id
            """,
            (self.user_id, category_id),
        ).fetchone()[0]
