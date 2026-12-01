from pathlib import Path

from alembic import op

revision = "0001_v1_baseline"
down_revision = None


def upgrade() -> None:
    script = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    if op.get_context().as_sql:
        op.execute(script.rstrip().removesuffix(';'))
    else:
        with op.get_bind().connection.driver_connection.cursor() as cursor:
            cursor.execute(script, prepare=False)


def downgrade() -> None:
    raise RuntimeError("Restore a database backup to remove the V1 baseline")
