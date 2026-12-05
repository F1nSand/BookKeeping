from sqlalchemy import create_engine, pool
from sqlalchemy.engine import URL, make_url

from alembic import context
from app.core.config import get_settings


def migration_url() -> URL:
    settings = get_settings()
    if not settings.db_url:
        raise RuntimeError("DB_URL is required for migrations")
    return make_url(settings.db_url.get_secret_value()).set(drivername="mysql+pymysql")


provided = context.config.attributes.get("connection")
if provided is not None:
    context.configure(connection=provided, transaction_per_migration=True)
    with context.begin_transaction():
        context.run_migrations()
elif context.is_offline_mode():
    context.configure(url=migration_url(), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(migration_url(), poolclass=pool.NullPool, hide_parameters=True)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, transaction_per_migration=True)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
