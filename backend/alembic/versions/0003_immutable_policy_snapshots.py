"""Enforce DB-level immutability on V1-V4 policy snapshot tables in schema `hf`.

Revision ID: 0003_immutable_policy_snapshots
Revises: 0002_accounts_and_media
Create Date: 2026-12-30

Notes:
- Additive only; never edits 0001_hf_extensions or 0002_accounts_and_media.
- Prevents UPDATE or DELETE on committed policy snapshot rows even for privileged
  connections, while still allowing INSERT of the next sequential version (V2..V4).
- Downgrade drops only the immutability triggers (never deletes snapshot rows).
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0003_immutable_policy_snapshots"
down_revision: Union[str, Sequence[str], None] = "0002_accounts_and_media"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SNAPSHOT_TABLES = (
    "versions",
    "departments",
    "fields",
    "categories",
    "required",
    "local_rules",
)


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql(
        """
        CREATE OR REPLACE FUNCTION hf.reject_policy_snapshot_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'Policy snapshot table %.% is immutable (version %)',
                TG_TABLE_SCHEMA, TG_TABLE_NAME, COALESCE(OLD.v::text, 'unknown');
        END;
        $$;
        """,
        execution_options={"no_parameters": True},
    )
    for tbl in _SNAPSHOT_TABLES:
        bind.exec_driver_sql(
            f"""
            DROP TRIGGER IF EXISTS immutable_snapshot_{tbl} ON hf.{tbl};
            CREATE TRIGGER immutable_snapshot_{tbl}
                BEFORE UPDATE OR DELETE ON hf.{tbl}
                FOR EACH ROW
                EXECUTE FUNCTION hf.reject_policy_snapshot_mutation();
            """,
            execution_options={"no_parameters": True},
        )


def downgrade() -> None:
    bind = op.get_bind()
    for tbl in _SNAPSHOT_TABLES:
        bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS immutable_snapshot_{tbl} ON hf.{tbl};")
    bind.exec_driver_sql("DROP FUNCTION IF EXISTS hf.reject_policy_snapshot_mutation();")
