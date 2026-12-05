from sqlalchemy import BigInteger, Column, Date, DateTime, MetaData, String, Table

metadata = MetaData()

expenses = Table(
    "expenses", metadata,
    Column("id", BigInteger, primary_key=True),
    Column("ledger_id", BigInteger, nullable=False),
    Column("created_by_user_id", BigInteger, nullable=False),
    Column("category_id", BigInteger, nullable=False),
    Column("category_scope_id", BigInteger, nullable=False),
    Column("amount_cents", BigInteger, nullable=False),
    Column("expense_date", Date, nullable=False),
    Column("expense_time", DateTime(), nullable=False),
    Column("deleted_at", DateTime()),
    Column("note", String(120), nullable=False),
    Column("source", String(20), nullable=False),
    Column("client_request_id", String(64)),
    Column("version", BigInteger, nullable=False),
)

expense_tags = Table(
    "expense_tags", metadata,
    Column("expense_id", BigInteger, primary_key=True),
    Column("tag_id", BigInteger, primary_key=True),
    Column("ledger_id", BigInteger, nullable=False),
)
