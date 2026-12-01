from uuid import uuid4

from psycopg import sql

from .support import BACKEND, PostgreSQLCase


class MigrationTests(PostgreSQLCase):
    def test_stamp_legacy_and_keep_legacy_writes_compatible(self):
        schema = "test_legacy_" + uuid4().hex
        identifier = sql.Identifier(schema)
        self.sql.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        self.addCleanup(self.sql.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))
        self.sql.execute(sql.SQL("SET search_path TO {}").format(identifier))
        docs = BACKEND.parent / "docs"
        for filename in ("schema.sql", "expense_patch_requests.sql"):
            self.sql.execute((docs / filename).read_text(encoding="utf-8"))

        def legacy_write(openid):
            user = self.sql.execute("INSERT INTO users (wx_openid) VALUES (%s) RETURNING id", (openid,)).fetchone()[0]
            category = self.sql.execute(
                "INSERT INTO categories (user_id, name) VALUES (%s, 'Legacy') RETURNING id", (user,),
            ).fetchone()[0]
            tag = self.sql.execute("""
                INSERT INTO tags (user_id, name, default_category_id) VALUES (%s, 'Legacy', %s)
                ON CONFLICT DO NOTHING RETURNING id
            """,
                (user, category),
            ).fetchone()[0]
            expense = self.sql.execute("""
                INSERT INTO expenses (user_id, category_id, amount_cents, expense_date, expense_time, client_request_id)
                VALUES (%s, %s, 111, CURRENT_DATE, NOW(), 'create-key') RETURNING id
            """, (user, category)).fetchone()[0]
            self.sql.execute("INSERT INTO expense_tags (expense_id, tag_id) VALUES (%s, %s)", (expense, tag))
            self.sql.execute("""
                INSERT INTO expense_patch_requests (user_id, client_request_id, expense_id)
                VALUES (%s, 'patch-key', %s)
            """, (user, expense))
            return user, category, tag, expense

        originals = [legacy_write("legacy-before")]
        self.migrate(schema, "0001_v1_baseline", stamp=True)
        self.migrate(schema)
        originals.append(legacy_write("legacy-after"))
        self.migrate(schema)  # Re-running upgrade is safe.
        for user, category, tag, expense in originals:
            row = self.sql.execute("""
                SELECT e.created_by_user_id, e.category_id, link.tag_id, p.client_request_id,
                       e.client_request_id, p.created_at IS NOT NULL
                FROM expenses e JOIN expense_tags link ON link.expense_id = e.id AND link.ledger_id = e.ledger_id
                JOIN expense_patch_requests p ON p.expense_id = e.id AND p.ledger_id = e.ledger_id
                JOIN ledgers l ON l.id = e.ledger_id AND l.personal_owner_user_id = e.user_id
                WHERE e.id = %s
            """, (expense,)).fetchone()
            self.assertEqual(row, (user, category, tag, "patch-key", "create-key", True))
