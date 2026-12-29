"""Alembic environment bound to the host SQLAlchemy engine (`app.database.engine`)."""
from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from app.database import DATABASE_URL_DIRECT, IS_SQLITE

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Always run Alembic DDL through the direct (non-pooler) PostgreSQL endpoint.
config.set_main_option("sqlalchemy.url", DATABASE_URL_DIRECT.replace("%", "%%"))
target_metadata = None


def run_migrations_offline() -> None:
    if IS_SQLITE:
        raise RuntimeError("hf extension migrations require PostgreSQL (postgresql+psycopg).")
    context.configure(
        url=DATABASE_URL_DIRECT,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    if IS_SQLITE:
        raise RuntimeError("hf extension migrations require PostgreSQL (postgresql+psycopg).")
    direct_engine = create_engine(DATABASE_URL_DIRECT, future=True)
    try:
        with direct_engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        direct_engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
