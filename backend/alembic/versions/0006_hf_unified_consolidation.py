"""Add origin tracking columns to `hf.cases` for unified consolidation.

Revision ID: 0006_hf_unified_consolidation
Revises: 0005_widen_mfa_secret
Create Date: 2026-12-30

Notes:
- Additive only; never modifies 0001..0005 or deletes any existing rows.
- Distinguishes LEGACY_V1 (308 original grievances), SYNTHETIC_TEST (7 test rows),
  HOST_API, and EXTENSION records inside the single authoritative `hf.cases` table.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_hf_unified_consolidation"
down_revision: Union[str, Sequence[str], None] = "0005_widen_mfa_secret"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = {c["name"] for c in insp.get_columns("cases", schema="hf")}
    if "source_origin" not in cols:
        op.add_column(
            "cases",
            sa.Column("source_origin", sa.Text(), nullable=False, server_default="EXTENSION"),
            schema="hf",
        )
        bind.exec_driver_sql(
            "ALTER TABLE hf.cases ADD CONSTRAINT ck_hf_cases_source_origin "
            "CHECK (source_origin IN ('LEGACY_V1', 'HOST_API', 'EXTENSION', 'SYNTHETIC_TEST'))"
        )
    if "legacy_status" not in cols:
        op.add_column("cases", sa.Column("legacy_status", sa.Text(), nullable=True), schema="hf")
    if "legacy_citizen_name" not in cols:
        op.add_column("cases", sa.Column("legacy_citizen_name", sa.Text(), nullable=True), schema="hf")
    idxs = {i["name"] for i in insp.get_indexes("cases", schema="hf")}
    if "ix_hf_cases_source_origin" not in idxs:
        op.create_index("ix_hf_cases_source_origin", "cases", ["source_origin", "id"], schema="hf")


def downgrade() -> None:
    import os

    if os.getenv("HF_ALLOW_DESTRUCTIVE_DOWNGRADE", "0") != "1":
        raise RuntimeError("Refusing destructive downgrade of 0006_hf_unified_consolidation.")
    op.drop_index("ix_hf_cases_source_origin", table_name="cases", schema="hf")
    op.drop_column("cases", "legacy_citizen_name", schema="hf")
    op.drop_column("cases", "legacy_status", schema="hf")
    op.drop_column("cases", "source_origin", schema="hf")
