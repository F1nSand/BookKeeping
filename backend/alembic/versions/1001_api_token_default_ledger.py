from alembic import op

revision = "1001_api_token_default_ledger"
down_revision = "1000_mysql_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE api_tokens ADD COLUMN default_ledger_id BIGINT NULL AFTER scopes")


def downgrade() -> None:
    op.execute("ALTER TABLE api_tokens DROP COLUMN default_ledger_id")
