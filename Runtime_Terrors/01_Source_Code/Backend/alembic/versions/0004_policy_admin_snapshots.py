"""Add Policy Admin snapshot, rejection, and impact audit tables.

Revision ID: 0004_policy_admin_snapshots
Revises: 0003_immutable_policy_snapshots
Create Date: 2026-12-30

Notes:
- Additive only; preserves single linear migration chain (0001 -> 0002 -> 0003 -> 0004).
- Supports read-only historical preview, side-by-side comparison, affected grievance
  reporting, invalid upload rejection logs, and isolated demo reset while preserving
  all grievance IDs, timestamps, evidence, and append-only audit logs.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_policy_admin_snapshots"
down_revision: Union[str, Sequence[str], None] = "0003_immutable_policy_snapshots"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    g_cols = {c["name"] for c in insp.get_columns("grievances")}
    if "policy_version" not in g_cols:
        op.add_column("grievances", sa.Column("policy_version", sa.String(16), nullable=False, server_default="V1"))
    if "missing_fields_json" not in g_cols:
        op.add_column("grievances", sa.Column("missing_fields_json", sa.JSON(), nullable=True))

    tables = set(insp.get_table_names())
    if "policy_snapshots" not in tables:
        op.create_table(
            "policy_snapshots",
            sa.Column("version_id", sa.String(8), primary_key=True),
            sa.Column("version_num", sa.Integer(), nullable=False, unique=True),
            sa.Column("content_digest", sa.String(64), nullable=False, unique=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("snapshot_json", sa.JSON(), nullable=False),
            sa.Column("activated_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("activated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
    snap_idx = {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("policy_snapshots")}
    if "ix_policy_snapshots_active" not in snap_idx:
        op.create_index("ix_policy_snapshots_active", "policy_snapshots", ["is_active"])

    if "policy_rejection_logs" not in tables:
        op.create_table(
            "policy_rejection_logs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("version_id", sa.String(8), nullable=False),
            sa.Column("actor_user_id", sa.Integer(), nullable=True),
            sa.Column("errors_json", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )

    if "policy_impact_logs" not in tables:
        op.create_table(
            "policy_impact_logs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("grievance_id", sa.String(64), sa.ForeignKey("grievances.grievance_id"), nullable=False),
            sa.Column("from_version", sa.String(8), nullable=False),
            sa.Column("to_version", sa.String(8), nullable=False),
            sa.Column("old_department", sa.String(255), nullable=True),
            sa.Column("new_department", sa.String(255), nullable=True),
            sa.Column("old_sla_deadline", sa.DateTime(timezone=True), nullable=True),
            sa.Column("new_sla_deadline", sa.DateTime(timezone=True), nullable=True),
            sa.Column("missing_fields_json", sa.JSON(), nullable=True),
            sa.Column("review_required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
    imp_idx = {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("policy_impact_logs")}
    if "ix_policy_impact_to_version" not in imp_idx:
        op.create_index("ix_policy_impact_to_version", "policy_impact_logs", ["to_version"])


def downgrade() -> None:
    import os

    if os.getenv("HF_ALLOW_DESTRUCTIVE_DOWNGRADE", "0") != "1":
        raise RuntimeError("Refusing destructive downgrade of 0004_policy_admin_snapshots.")
    op.drop_table("policy_impact_logs")
    op.drop_table("policy_rejection_logs")
    op.drop_table("policy_snapshots")
    op.drop_column("grievances", "missing_fields_json")
    op.drop_column("grievances", "policy_version")
