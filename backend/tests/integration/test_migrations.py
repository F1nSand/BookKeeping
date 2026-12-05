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
        self.assertEqual(self.sql.execute("SELECT version_num FROM alembic_version").fetchone()[0], "1000_mysql_baseline")
        self.assertEqual(self.sql.execute("SELECT COUNT(*) FROM categories WHERE is_system").fetchone()[0], 9)
        self.assertEqual(self.sql.execute("SELECT COUNT(*) FROM system_tag_templates").fetchone()[0], 17)
