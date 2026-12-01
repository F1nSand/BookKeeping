from alembic import op

revision = "0002_patch_created_at"
down_revision = "0001_v1_baseline"


def upgrade() -> None:
    op.execute("ALTER TABLE expense_patch_requests ADD COLUMN created_at timestamptz NOT NULL DEFAULT now()")


def downgrade() -> None:
    op.execute("ALTER TABLE expense_patch_requests DROP COLUMN created_at")
