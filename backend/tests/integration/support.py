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
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker

from alembic import command
from app.core.config import Settings, get_settings
from app.core.security import issue_access_token
from app.db.session import create_engine as create_app_engine
from app.db.session import get_db_session
from app.main import create_app

TEST_DB_URL = os.getenv("TEST_DB_URL")
TEST_KEY = "catalog-integration-test-signing-key"
BACKEND = Path(__file__).resolve().parents[2]


SCHEMA_SQL = BACKEND / "alembic" / "versions" / "2000_pg_baseline.sql"


@unittest.skipUnless(TEST_DB_URL, "Set TEST_DB_URL to run PostgreSQL integration tests")
class PostgresCase(unittest.TestCase):
    def migrate(self, database, *, skip_seed=False):
        engine = create_engine(self.url.set(database=database))
        try:
            config = Config(str(BACKEND / "alembic.ini"))
            if skip_seed:
                from argparse import Namespace
                config.cmd_opts = Namespace(x=["skip_seed=1"])
            with engine.connect() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
        finally:
            engine.dispose()

    def new_database(self):
        database = "test_ledger_" + uuid4().hex
        name = sql.Identifier(database)
        self.admin.execute(sql.SQL("CREATE DATABASE {}").format(name))
        self.addCleanup(self.admin.execute, sql.SQL("DROP DATABASE {}").format(name))
        self.sql = psycopg.connect(self.dsn, dbname=database, autocommit=True, options="-c timezone=UTC")
        self.addCleanup(self.sql.close)
        return database

    def setUp(self):
        self.runner = asyncio.Runner(loop_factory=asyncio.SelectorEventLoop)
        self.addCleanup(self.runner.close)
        self.url = make_url(TEST_DB_URL).set(drivername="postgresql+psycopg")
        self.dsn = self.url.set(drivername="postgresql").render_as_string(hide_password=False)
        self.admin = psycopg.connect(self.dsn, autocommit=True)
        self.addCleanup(self.admin.close)
        database = self.new_database()
        self.migrate(database)
        self.user_id = self.user("user")
        self.other_id = self.user("other")
        self.fallback_id = self.sql.execute("SELECT id FROM categories WHERE is_fallback").fetchone()[0]

        engine = create_app_engine(Settings(
            _env_file=None, env="test", db_ssl_mode="disabled", db_ssl_ca="", db_url=self.url.set(database=database).render_as_string(hide_password=False),
        ))
        assert engine is not None
        self.addCleanup(lambda: self.runner.run(engine.dispose()))
        sessions = self.sessions = async_sessionmaker(engine)
        self.app = create_app()
        # AnyIO requires entry and exit of the MCP task group in the same task.
        ready = self.runner.get_loop().create_future()
        stop = asyncio.Event()

        async def serve():
            try:
                async with self.app.router.lifespan_context(self.app):
                    ready.set_result(None)
                    await stop.wait()
            except BaseException as exc:
                if not ready.done():
                    ready.set_exception(exc)
                raise

        async def start():
            task = asyncio.create_task(serve())
            await ready
            return task

        with patch("app.main.get_settings", return_value=Settings.model_validate({"env": "test", "db_url": None})):
            task = self.runner.run(start())

        async def shutdown():
            stop.set()
            await task

        self.addCleanup(lambda: self.runner.run(shutdown()))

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

    def user(self, openid):
        user = self.sql.execute("INSERT INTO users (wx_openid) VALUES (%s) RETURNING id", (openid,)).fetchone()[0]
        ledger = self.sql.execute(
            "INSERT INTO ledgers (kind, personal_owner_user_id) VALUES ('personal', %s) RETURNING id", (user,),
        ).fetchone()[0]
        self.sql.execute(
            "INSERT INTO ledger_members (ledger_id, user_id, role) VALUES (%s, %s, 'admin')", (ledger, user),
        )
        return user

    def personal(self, user_id):
        return self.sql.execute(
            "SELECT id FROM ledgers WHERE personal_owner_user_id = %s", (user_id,),
        ).fetchone()[0]

    def expense(self, category_id, user_id=None):
        user_id = self.user_id if user_id is None else user_id
        return self.sql.execute(
            """
            INSERT INTO expenses (ledger_id, created_by_user_id, category_id,
                                  amount_cents, expense_date, expense_time)
            SELECT %s, %s, id, 100, CURRENT_DATE, NOW() FROM categories WHERE id = %s RETURNING id
            """,
            (self.personal(user_id), user_id, category_id),
        ).fetchone()[0]
