"""Alembic environment bound to the host SQLAlchemy engine (`app.database.engine`)."""
from __future__ import annotations

from logging.config import fileConfig

from alembic import context

from app.database import DATABASE_URL, IS_SQLITE, engine

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Never echo secrets or override with a separate DSN; reuse the host database module.
config.set_main_option("sqlalchemy.url", DATABASE_URL.replace("%", "%%"))
target_metadata = None


def run_migrations_offline() -> None:
    if IS_SQLITE:
        raise RuntimeError("hf extension migrations require PostgreSQL (postgresql+psycopg).")
    context.configure(
        url=DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    if IS_SQLITE:
        raise RuntimeError("hf extension migrations require PostgreSQL (postgresql+psycopg).")
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
