"""Additive migration for account lifecycle (4 ops / 5 roles) and private image/evidence review.

Revision ID: 0002_accounts_and_media
Revises: 0001_hf_extensions
Create Date: 2026-12-30

Notes:
- Additive only: never drops or modifies `0001_hf_extensions` or existing rows.
- Adds scoped columns to `public.users` and `public.grievances`, plus invitation,
  manager assignment, citizen draft, quarantined attachment, evidence submission,
  append-only review history, redacted account audit, and shared rate limit tables.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_accounts_and_media"
down_revision: Union[str, Sequence[str], None] = "0001_hf_extensions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _add_col_if_missing(table: str, column: sa.Column) -> None:
    insp = sa.inspect(op.get_bind())
    existing = {c["name"] for c in insp.get_columns(table)}
    if column.name not in existing:
        op.add_column(table, column)


def _create_index_if_missing(name: str, table: str, columns: list[str]) -> None:
    insp = sa.inspect(op.get_bind())
    existing = {i["name"] for i in insp.get_indexes(table)}
    if name not in existing:
        op.create_index(name, table, columns)


def _has_table(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    # Additive columns on public.users (idempotent if base table existed prior to Alembic)
    _add_col_if_missing("users", sa.Column("district", sa.String(100), nullable=False, server_default="Nanded"))
    _add_col_if_missing("users", sa.Column("department_id", sa.String(32), nullable=True))
    _add_col_if_missing("users", sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.text("true")))
    _add_col_if_missing("users", sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    _add_col_if_missing("users", sa.Column("mfa_secret", sa.String(128), nullable=True))
    _add_col_if_missing("users", sa.Column("session_version", sa.Integer(), nullable=False, server_default="1"))
    _add_col_if_missing("users", sa.Column("invited_by_user_id", sa.Integer(), nullable=True))
    _create_index_if_missing("ix_users_department_id", "users", ["department_id"])

    # Additive columns on public.grievances
    _add_col_if_missing("grievances", sa.Column("rev", sa.Integer(), nullable=False, server_default="1"))
    _add_col_if_missing("grievances", sa.Column("repair_cycle", sa.Integer(), nullable=False, server_default="1"))
    _add_col_if_missing("grievances", sa.Column("site_reference", sa.String(120), nullable=True))

    if not _has_table("staff_invitations"):
        op.create_table(
            "staff_invitations",
            sa.Column("invitation_id", sa.String(64), primary_key=True),
            sa.Column("idempotency_key", sa.String(128), nullable=True, unique=True),
            sa.Column("contact_normalized", sa.String(255), nullable=False),
            sa.Column("inviter_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("target_role", sa.String(32), nullable=False),
            sa.Column("district", sa.String(100), nullable=False, server_default="Nanded"),
            sa.Column("department_id", sa.String(32), nullable=True),
            sa.Column("taluka", sa.String(100), nullable=True),
            sa.Column("token_digest", sa.String(64), nullable=False, unique=True),
            sa.Column("status", sa.String(24), nullable=False, server_default="PENDING"),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("accepted_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("revoked_reason", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
    _create_index_if_missing("ix_staff_inv_contact", "staff_invitations", ["contact_normalized"])
    _create_index_if_missing("ix_staff_inv_status", "staff_invitations", ["status"])

    if not _has_table("staff_invitation_inbox"):
        op.create_table(
            "staff_invitation_inbox",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("recipient_contact", sa.String(255), nullable=False),
            sa.Column("purpose", sa.String(32), nullable=False),
            sa.Column("reference_id", sa.String(64), nullable=False),
            sa.Column("token_once", sa.String(128), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )

    if not _has_table("manager_assignments"):
        op.create_table(
            "manager_assignments",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("manager_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("role", sa.String(32), nullable=False),
            sa.Column("district", sa.String(100), nullable=False, server_default="Nanded"),
            sa.Column("department_id", sa.String(32), nullable=True),
            sa.Column("taluka", sa.String(100), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("end_reason", sa.String(255), nullable=True),
        )

    if not _has_table("citizen_verification_tokens"):
        op.create_table(
            "citizen_verification_tokens",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("token_digest", sa.String(64), nullable=False, unique=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )

    if not _has_table("account_audit_events"):
        op.create_table(
            "account_audit_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("event_type", sa.String(64), nullable=False),
            sa.Column("actor_user_id", sa.Integer(), nullable=True),
            sa.Column("actor_label", sa.String(128), nullable=False, server_default="SYSTEM"),
            sa.Column("target_user_id", sa.Integer(), nullable=True),
            sa.Column("invitation_id", sa.String(64), nullable=True),
            sa.Column("detail", sa.Text(), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )

    if not _has_table("rate_limit_buckets"):
        op.create_table(
            "rate_limit_buckets",
            sa.Column("bucket_key", sa.String(255), primary_key=True),
            sa.Column("window_minute", sa.Integer(), primary_key=True),
            sa.Column("count", sa.Integer(), nullable=False, server_default="1"),
        )

    if not _has_table("citizen_drafts"):
        op.create_table(
            "citizen_drafts",
            sa.Column("draft_id", sa.String(64), primary_key=True),
            sa.Column("citizen_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("raw_text", sa.Text(), nullable=False, server_default=""),
            sa.Column("category_id", sa.String(32), nullable=True),
            sa.Column("taluka", sa.String(100), nullable=False, server_default="Nanded"),
            sa.Column("locality", sa.String(120), nullable=False, server_default="Unspecified"),
            sa.Column("answers_json", sa.JSON(), nullable=True),
            sa.Column("status", sa.String(24), nullable=False, server_default="SAVED"),
            sa.Column("submitted_grievance_id", sa.String(64), sa.ForeignKey("grievances.grievance_id"), nullable=True),
            sa.Column("rev", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )

    if not _has_table("attachments"):
        op.create_table(
            "attachments",
            sa.Column("attachment_id", sa.String(64), primary_key=True),
            sa.Column("idempotency_key", sa.String(128), nullable=True, unique=True),
            sa.Column("draft_id", sa.String(64), sa.ForeignKey("citizen_drafts.draft_id"), nullable=True),
            sa.Column("grievance_id", sa.String(64), sa.ForeignKey("grievances.grievance_id"), nullable=True),
            sa.Column("task_id", sa.String(64), nullable=True),
            sa.Column("uploader_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("uploader_role", sa.String(32), nullable=False),
            sa.Column("purpose", sa.String(16), nullable=False),
            sa.Column("object_key", sa.String(255), nullable=False, unique=True),
            sa.Column("preview_object_key", sa.String(255), nullable=True),
            sa.Column("validated_mime", sa.String(32), nullable=False),
            sa.Column("width", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("height", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("byte_size", sa.Integer(), nullable=False),
            sa.Column("sha256", sa.String(64), nullable=False),
            sa.Column("scan_status", sa.String(24), nullable=False, server_default="QUARANTINED"),
            sa.Column("scan_reason", sa.String(255), nullable=True),
            sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("restricted_lat", sa.Float(), nullable=True),
            sa.Column("restricted_lon", sa.Float(), nullable=True),
            sa.Column("restricted_accuracy_m", sa.Float(), nullable=True),
            sa.Column("location_reference", sa.String(120), nullable=True),
            sa.Column("landmark_confirmed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("repair_cycle", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("retention_state", sa.String(24), nullable=False, server_default="ACTIVE"),
            sa.CheckConstraint(
                "(draft_id IS NOT NULL AND grievance_id IS NULL) OR (draft_id IS NULL AND grievance_id IS NOT NULL)",
                name="ck_attachment_single_owner",
            ),
            sa.CheckConstraint("purpose IN ('ISSUE', 'BEFORE', 'AFTER')", name="ck_attachment_purpose"),
            sa.CheckConstraint("scan_status IN ('QUARANTINED', 'CLEAN', 'REJECTED')", name="ck_attachment_scan_status"),
        )
    _create_index_if_missing("ix_attachments_sha256", "attachments", ["sha256"])

    if not _has_table("evidence_submissions"):
        op.create_table(
            "evidence_submissions",
            sa.Column("evidence_id", sa.String(64), primary_key=True),
            sa.Column("grievance_id", sa.String(64), sa.ForeignKey("grievances.grievance_id"), nullable=False),
            sa.Column("task_id", sa.String(64), nullable=True),
            sa.Column("submitted_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("repair_cycle", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("evidence_mode", sa.String(24), nullable=False, server_default="before_after"),
            sa.Column("baseline_attachment_id", sa.String(64), sa.ForeignKey("attachments.attachment_id"), nullable=True),
            sa.Column("after_attachment_id", sa.String(64), sa.ForeignKey("attachments.attachment_id"), nullable=True),
            sa.Column("work_note", sa.Text(), nullable=False, server_default=""),
            sa.Column("landmark_confirmed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("uncertainty_flags", sa.JSON(), nullable=True),
            sa.Column("review_decision", sa.String(24), nullable=False, server_default="PENDING"),
            sa.Column("reviewer_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("review_reason", sa.Text(), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ai_assessment_status", sa.String(24), nullable=False, server_default="NOT_RUN"),
            sa.Column("ai_evidence_ids", sa.JSON(), nullable=True),
            sa.Column("ai_uncertainty", sa.Text(), nullable=True),
            sa.Column("ai_model_version", sa.String(64), nullable=True),
            sa.Column("ai_findings", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint(
                "review_decision IN ('PENDING', 'APPROVED', 'REJECTED', 'NEEDS_MORE_EVIDENCE')",
                name="ck_evidence_decision",
            ),
            sa.CheckConstraint("submitted_by_user_id <> reviewer_user_id", name="ck_no_self_review"),
        )

    if not _has_table("evidence_review_history"):
        op.create_table(
            "evidence_review_history",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("evidence_id", sa.String(64), sa.ForeignKey("evidence_submissions.evidence_id"), nullable=False),
            sa.Column("grievance_id", sa.String(64), sa.ForeignKey("grievances.grievance_id"), nullable=False),
            sa.Column("reviewer_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("decision", sa.String(24), nullable=False),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )


def downgrade() -> None:
    import os

    if os.getenv("HF_ALLOW_DESTRUCTIVE_DOWNGRADE", "0") != "1":
        raise RuntimeError(
            "Refusing destructive downgrade of 0002_accounts_and_media to preserve post-cutover records."
        )
    for tbl in (
        "evidence_review_history",
        "evidence_submissions",
        "attachments",
        "citizen_drafts",
        "rate_limit_buckets",
        "account_audit_events",
        "citizen_verification_tokens",
        "manager_assignments",
        "staff_invitation_inbox",
        "staff_invitations",
    ):
        op.drop_table(tbl)
    for col in ("site_reference", "repair_cycle", "rev"):
        op.drop_column("grievances", col)
    op.drop_index("ix_users_department_id", table_name="users")
    for col in (
        "invited_by_user_id",
        "session_version",
        "mfa_secret",
        "mfa_enabled",
        "is_verified",
        "department_id",
        "district",
    ):
        op.drop_column("users", col)
