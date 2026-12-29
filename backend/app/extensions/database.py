"""Share the host SQLAlchemy 2.0 engine. No second pool, seeding or new DB URL."""

from contextlib import contextmanager
from psycopg.rows import dict_row
from sqlalchemy import Engine, MetaData, Table
from sqlalchemy.dialects.postgresql import insert


class HostPool:
    def __init__(self, engine: Engine):
        if (engine.dialect.name, engine.dialect.driver) != (
            "postgresql",
            "psycopg",
        ) or engine.dialect.is_async:
            raise TypeError("Expected synchronous postgresql+psycopg SQLAlchemy engine")
        self.engine = engine

    @contextmanager
    def connection(self):
        with self.engine.connect() as handle:
            db = handle.connection.driver_connection
            old = db.row_factory
            try:
                db.row_factory = dict_row
                yield db
            finally:
                db.row_factory = old


def metadata(engine: Engine):
    """Reflect the migrated schema without mutating the host declarative registry."""
    m = MetaData(schema="hf")
    m.reflect(bind=engine, views=True)
    return m


def sync_principal(
    session, principal: Table, *, uid, role, department=None, taluka=None, enabled
):
    """Call from the trusted provisioning path using its existing SQLAlchemy transaction."""
    if uid is None or not str(uid).strip() or type(enabled) is not bool:
        raise ValueError("Invalid identity")
    values = dict(
        kind="DUTY_OFFICER" if role == "OFFICER" else role,
        dept=department,
        taluka=taluka,
        enabled=enabled,
    )
    stmt = insert(principal).values(uid=str(uid), **values)
    session.execute(
        stmt.on_conflict_do_update(index_elements=[principal.c.uid], set_=values)
    )
