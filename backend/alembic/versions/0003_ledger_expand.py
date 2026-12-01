from pathlib import Path

from alembic import op

revision = "0003_ledger_expand"
down_revision = "0002_patch_created_at"


def upgrade() -> None:
    script = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    if op.get_context().as_sql:
        op.execute(script.rstrip().removesuffix(";"))
    else:
        with op.get_bind().connection.driver_connection.cursor() as cursor:
            cursor.execute(script, prepare=False)


def downgrade() -> None:
    raise RuntimeError("Use the previous application image with the expanded schema")
