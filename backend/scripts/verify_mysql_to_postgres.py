"""Read-only reconciliation of a stopped MySQL snapshot and its PostgreSQL copy."""
from scripts.migrate_mysql_to_postgres import run

if __name__ == "__main__":
    raise SystemExit(run("verify"))
