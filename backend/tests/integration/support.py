import asyncio
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import pymysql
from alembic.config import Config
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


SCHEMA_SQL = BACKEND / "alembic" / "versions" / "1000_mysql_baseline.sql"


class DatabaseClient:
    def __init__(self, url):
        self.connection = pymysql.connect(
            host=url.host or "127.0.0.1", port=url.port or 3306,
            user=url.username, password=url.password or "", charset="utf8mb4", autocommit=True,
            init_command="SET SESSION time_zone = '+00:00'",
        )

    def execute(self, statement, params=None):
        cursor = self.connection.cursor()
        cursor.execute(statement, params)
        return cursor


@unittest.skipUnless(TEST_DB_URL, "Set TEST_DB_URL to run MySQL integration tests")
class MySQLCase(unittest.TestCase):
    def migrate(self, database):
        engine = create_engine(self.url.set(drivername="mysql+pymysql", database=database))
        try:
            config = Config(str(BACKEND / "alembic.ini"))
            with engine.connect() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
        finally:
            engine.dispose()

    def new_database(self):
        database = "test_ledger_" + uuid4().hex
        self.sql.execute(f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4")
        self.addCleanup(self.sql.execute, f"DROP DATABASE `{database}`")
        self.sql.connection.select_db(database)
        return database

    def setUp(self):
        self.runner = asyncio.Runner()
        self.addCleanup(self.runner.close)
        self.url = make_url(TEST_DB_URL)
        self.sql = DatabaseClient(self.url)
        self.addCleanup(self.sql.connection.close)
        database = self.new_database()
        self.migrate(database)
        self.user_id = self.user("user")
        self.other_id = self.user("other")
        self.fallback_id = self.sql.execute("SELECT id FROM categories WHERE is_fallback").fetchone()[0]

        engine = create_app_engine(Settings(
            env="test", db_url=self.url.set(drivername="mysql+asyncmy", database=database).render_as_string(hide_password=False),
        ))
        assert engine is not None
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

    def user(self, openid):
        user = self.sql.execute("INSERT INTO users (wx_openid) VALUES (%s)", (openid,)).lastrowid
        ledger = self.sql.execute(
            "INSERT INTO ledgers (kind, personal_owner_user_id) VALUES ('personal', %s)", (user,),
        ).lastrowid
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
            INSERT INTO expenses (ledger_id, created_by_user_id, category_id, category_scope_id,
                                  amount_cents, expense_date, expense_time)
            SELECT %s, %s, id, scope_id, 100, CURRENT_DATE, NOW(6) FROM categories WHERE id = %s
            """,
            (self.personal(user_id), user_id, category_id),
        ).lastrowid
