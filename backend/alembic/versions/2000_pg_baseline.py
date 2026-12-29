"""PostgreSQL 16, fresh databases only."""
from pathlib import Path

from alembic import context, op

revision = "2000_pg_baseline"
down_revision = None


def upgrade() -> None:
    args = context.get_x_argument(as_dictionary=True)
    if set(args) - {"skip_seed"} or args.get("skip_seed", "0") not in {"0", "1"}:
        raise ValueError("Expected -x skip_seed=0 or -x skip_seed=1")
    source = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    schema, seed = source.split("-- Manual stamp")[0].split("-- Seed data")
    # Keep PL/pgSQL bodies intact and leave transaction control to Alembic.
    op.execute(schema.split("BEGIN;", 1)[1])
    if args.get("skip_seed") != "1":
        op.execute(seed)


def downgrade() -> None:
    raise RuntimeError("Restore a backup or use a new database.")
