"""Create additive `hf` extension schema (isolated from legacy `public` tables).

Revision ID: 0001_hf_extensions
Revises: None
Create Date: 2026-12-30

Notes:
- Precreate NOLOGIN roles `hf_api`, `hf_scanner`, `hf_worker` before running with HF_APPLY_GRANTS=1.
- Never modifies or drops existing `public` tables (`users`, `grievances`, `rag_cases`, etc.).
- Downgrade is guarded so post-cutover writes are preserved unless explicitly approved.
"""
from __future__ import annotations

import os
from typing import Sequence, Union

from alembic import op

from app.extensions import migration

revision: str = "0001_hf_extensions"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    apply_grants = os.getenv("HF_APPLY_GRANTS", "0") == "1"
    migration.apply(op.get_bind(), grants=apply_grants)


def downgrade() -> None:
    # Preserve post-cutover writes by default. Only allow destructive drop in isolated clones.
    if os.getenv("HF_ALLOW_DESTRUCTIVE_DOWNGRADE", "0") != "1":
        raise RuntimeError(
            "Refusing destructive downgrade of schema `hf` to preserve post-cutover records. "
            "Set HF_ALLOW_DESTRUCTIVE_DOWNGRADE=1 only on an isolated rehearsal clone."
        )
    op.get_bind().exec_driver_sql("DROP SCHEMA IF EXISTS hf CASCADE")

