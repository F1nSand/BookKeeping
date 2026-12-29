from psycopg.errors import CheckViolation, UniqueViolation

from .support import SCHEMA_SQL, PostgresCase


def schema(connection):
    return connection.execute("""
        SELECT table_name, column_name, data_type, is_nullable, is_identity, column_default
        FROM information_schema.columns WHERE table_schema = 'public'
        UNION ALL
        SELECT tablename, indexname, indexdef, '', '', '' FROM pg_indexes WHERE schemaname='public'
        UNION ALL
        SELECT event_object_table, trigger_name, action_statement, action_timing, event_manipulation, ''
        FROM information_schema.triggers WHERE trigger_schema='public'
        UNION ALL
        SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid), '', '', ''
        FROM pg_constraint WHERE connamespace='public'::regnamespace
        ORDER BY 1,2,3,4,5
    """).fetchall()


class MigrationTests(PostgresCase):
    def test_install_sql_and_alembic_create_equivalent_databases(self):
        expected = schema(self.sql)
        manual = self.new_database()
        self.sql.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
        self.migrate(manual)
        self.assertEqual(schema(self.sql), expected)
        self.assertEqual(self.sql.execute("SELECT version_num FROM alembic_version").fetchone()[0], "2000_pg_baseline")
        self.assertEqual(self.sql.execute("SELECT count(*) FROM categories WHERE is_system").fetchone()[0], 9)
        self.assertEqual(self.sql.execute("SELECT count(*) FROM system_tag_templates").fetchone()[0], 17)
        self.assertEqual(self.sql.execute("SELECT nextval('categories_id_seq')").fetchone()[0], 10)
        empty = self.new_database()
        self.migrate(empty, skip_seed=True)
        self.migrate(empty)
        self.assertEqual(schema(self.sql), expected)
        for table in ("categories", "system_tag_templates"):
            self.assertEqual(self.sql.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_constraints_and_history(self):
        first, second = self.personal(self.user_id), self.personal(self.other_id)
        category, original = self.sql.execute("""
            INSERT INTO categories (ledger_id, name, updated_at) VALUES (%s, 'A', '2000-01-01')
            RETURNING id, updated_at
        """, (first,)).fetchone()
        self.assertEqual(original.year, 2000)
        self.assertGreater(self.sql.execute(
            "UPDATE categories SET name='B' WHERE id=%s RETURNING updated_at", (category,)
        ).fetchone()[0], original)
        with self.assertRaises(UniqueViolation):
            self.sql.execute("INSERT INTO categories (is_system,is_fallback,name) VALUES (true,true,'duplicate')")
        with self.assertRaises(CheckViolation):
            self.sql.execute("UPDATE categories SET ledger_id=%s WHERE id=%s", (second, category))
        with self.assertRaises(CheckViolation):
            self.sql.execute("INSERT INTO tags (ledger_id,name,default_category_id) VALUES (%s,'x',%s)",
                             (second, category))
        expense = self.expense(self.fallback_id)
        for assignment in ("version=0", "amount_cents=0", f"ledger_id={second}, created_by_user_id={self.other_id}"):
            with self.assertRaises(CheckViolation):
                self.sql.execute(f"UPDATE expenses SET {assignment} WHERE id=%s", (expense,))
