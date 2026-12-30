"""Add complaint translation columns to grievances

Revision ID: 0007_complaint_translation
Revises: 0006_hf_unified_consolidation
Create Date: 2026-12-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007_complaint_translation"
down_revision: Union[str, Sequence[str], None] = "0006_hf_unified_consolidation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = {c["name"] for c in insp.get_columns("grievances")}
    with op.batch_alter_table("grievances") as batch:
        if "original_complaint_text" not in cols:
            batch.add_column(sa.Column("original_complaint_text", sa.Text(), nullable=True))
        if "original_language" not in cols:
            batch.add_column(sa.Column("original_language", sa.String(length=32), nullable=True))
        if "translated_complaint_text" not in cols:
            batch.add_column(sa.Column("translated_complaint_text", sa.Text(), nullable=True))
        if "translation_status" not in cols:
            batch.add_column(sa.Column("translation_status", sa.String(length=32), nullable=False, server_default="NOT_NEEDED"))
        if "translation_provider" not in cols:
            batch.add_column(sa.Column("translation_provider", sa.String(length=64), nullable=False, server_default="none"))


def downgrade() -> None:
    with op.batch_alter_table("grievances") as batch:
        batch.drop_column("translation_provider")
        batch.drop_column("translation_status")
        batch.drop_column("translated_complaint_text")
        batch.drop_column("original_language")
        batch.drop_column("original_complaint_text")
