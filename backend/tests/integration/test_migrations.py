from .support import SCHEMA_SQL, MySQLCase


class MigrationTests(MySQLCase):
    def test_install_sql_and_alembic_create_equivalent_databases(self):
        expected = self.sql.execute("SHOW TABLES").fetchall()
        manual_database = self.new_database()
        for statement in SCHEMA_SQL.read_text(encoding="utf-8").split(";"):
            if statement.strip():
                self.sql.execute(statement)
        self.migrate(manual_database)
        self.assertEqual(self.sql.execute("SHOW TABLES").fetchall(), expected)
        self.assertEqual(
            self.sql.execute("SELECT version_num FROM alembic_version").fetchone()[0],
            "1001_api_token_default_ledger",
        )
        token_columns = {row[0] for row in self.sql.execute("SHOW COLUMNS FROM api_tokens").fetchall()}
        self.assertIn("default_ledger_id", token_columns)
        self.assertEqual(self.sql.execute("SELECT COUNT(*) FROM categories WHERE is_system").fetchone()[0], 9)
        self.assertEqual(self.sql.execute("SELECT COUNT(*) FROM system_tag_templates").fetchone()[0], 17)
