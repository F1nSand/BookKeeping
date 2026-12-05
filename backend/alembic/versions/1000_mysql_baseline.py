from pathlib import Path

from alembic import op

revision = "1000_mysql_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    schema = source.split("-- Alembic stamp for manual installation", 1)[0]
    for command in schema.split(";"):
        if command.strip():
            op.execute(command.strip())


def downgrade() -> None:
    raise RuntimeError("The MySQL baseline is irreversible. Restore a backup or use a new database.")
