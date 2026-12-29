"""Widen `users.mfa_secret` to VARCHAR(255) to store Fernet-encrypted TOTP secrets.

Revision ID: 0005_widen_mfa_secret
Revises: 0004_policy_admin_snapshots
Create Date: 2026-12-30

Discovered during live PostgreSQL 18 testing: `enc:v1:<fernet>` exceeds 128 chars.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_widen_mfa_secret"
down_revision: Union[str, Sequence[str], None] = "0004_policy_admin_snapshots"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("users", "mfa_secret", type_=sa.String(255), existing_type=sa.String(128))


def downgrade() -> None:
    # Only safe if no encrypted secrets longer than 128 chars exist.
    op.alter_column("users", "mfa_secret", type_=sa.String(128), existing_type=sa.String(255))
