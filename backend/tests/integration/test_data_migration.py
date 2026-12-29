import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.services.api_token_service import generate_pat

from .support import BACKEND, PostgresCase


@unittest.skipUnless(os.getenv("TEST_MYSQL_URL"), "Set TEST_MYSQL_URL for the isolated MySQL 8 migration test")
class DataMigrationTests(PostgresCase):
    def test_snapshot_import_and_reconciliation(self):
        from scripts.migrate_mysql_to_postgres import (
            MigrationError,
            source_connection,
            transfer,
        )

        mysql = source_connection(os.environ["TEST_MYSQL_URL"])
        self.addCleanup(mysql.close)
        database = "test_ledger_" + uuid4().hex
        with mysql.cursor() as cursor:
            cursor.execute(f"CREATE DATABASE {database}")
            self.addCleanup(mysql.query, f"DROP DATABASE {database}")
            mysql.select_db(database)
            for statement in (BACKEND / "tests/fixtures/mysql_1001.sql").read_text(encoding="utf-8").split(";"):
                if statement.strip():
                    cursor.execute(statement)
            cursor.execute("INSERT INTO users(id,wx_openid) VALUES (25,'fixture')")
            cursor.execute("INSERT INTO ledgers(id,kind,personal_owner_user_id) VALUES (4,'personal',25),(8,'shared',NULL)")
            cursor.execute("INSERT INTO ledger_members VALUES (4,25,'admin',NULL),(8,25,'admin',NULL)")
            cursor.execute("INSERT INTO ledger_roster_locks VALUES (8)")
            cursor.execute("INSERT INTO tags(id,ledger_id,name) VALUES (10,8,'水果')")
            cursor.execute("""
                INSERT INTO expenses(id, ledger_id, created_by_user_id, category_id, amount_cents, expense_date,
                                     expense_time, source, updated_at)
                VALUES (31,8,25,1,123,'2026-12-03','2026-12-02 16:00:00.123456','mcp','2026-12-04')
            """)
            cursor.execute("INSERT INTO expense_tags(ledger_id,expense_id,tag_id) VALUES (8,31,10)")
            cursor.execute("INSERT INTO expense_patch_requests(ledger_id,client_request_id,expense_id) VALUES (8,'a',31)")
            cursor.execute("""
                INSERT INTO ledger_invites(ledger_id,created_by_user_id,code,expires_at)
                VALUES (8,25,'demo','2027-12-01')
            """)
            self.migrate(self.new_database(), skip_seed=True)
            transfer(self.sql, mysql, "apply")
            transfer(self.sql, mysql, "verify")
            for table in ("api_tokens", "filter_presets"):
                self.assertEqual(self.sql.execute(f"SELECT nextval('{table}_id_seq')").fetchone(), (1,))
            cursor.execute("""
                INSERT INTO filter_presets(ledger_id,name,filter_config)
                VALUES (8,'fixture',JSON_OBJECT('n',3,'nested',JSON_ARRAY('中文',1.25)))
            """)
            _, prefix, digest = generate_pat()
            cursor.execute("""
                INSERT INTO api_tokens(user_id,name,token_prefix,token_hash,default_ledger_id)
                VALUES (25,'test',%s,%s,8)
            """, (prefix, digest))
        self.migrate(self.new_database(), skip_seed=True)
        transfer(self.sql, mysql, "check")
        with mysql.cursor() as cursor:
            cursor.execute("DELETE FROM ledger_roster_locks WHERE ledger_id=8")
            with self.assertRaisesRegex(MigrationError, "shared ledger mismatch"):
                transfer(self.sql, mysql, "check")
            cursor.execute("INSERT INTO ledger_roster_locks VALUES (8)")
        with (
            patch("scripts.migrate_mysql_to_postgres.verify", side_effect=MigrationError("forced")),
            self.assertRaisesRegex(MigrationError, "forced"),
        ):
            transfer(self.sql, mysql, "apply")
        self.assertEqual(self.sql.execute("SELECT count(*) FROM users").fetchone(), (0,))
        transfer(self.sql, mysql, "apply")
        transfer(self.sql, mysql, "verify")
        self.assertEqual(self.sql.execute("SELECT count(*) FROM ledger_roster_locks").fetchone(), (1,))
        self.assertEqual(self.sql.execute("SELECT extract(microseconds from expense_time) FROM expenses").fetchone()[0],
                         123456)
        self.assertEqual(self.sql.execute("SELECT nextval('users_id_seq')").fetchone(), (26,))
        with self.assertRaisesRegex(MigrationError, "empty target"):
            transfer(self.sql, mysql, "apply")

        async def check_imported_token():
            from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

            from app.repositories.api_tokens import authenticate

            engine = create_async_engine(self.url.set(database=self.sql.info.dbname))
            try:
                async with AsyncSession(engine) as session:
                    token = await authenticate(session, digest)
                    self.assertEqual((token.principal.user_id, token.default_ledger_id), (25, 8))
            finally:
                await engine.dispose()

        self.runner.run(check_imported_token())
        self.sql.execute("UPDATE expenses SET amount_cents=124")
        with self.assertRaisesRegex(MigrationError, "expenses: row mismatch"):
            transfer(self.sql, mysql, "verify")
