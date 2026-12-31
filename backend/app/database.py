"""
Database layer for Runtime Terrors (HackFusion 4.0).

Supports PostgreSQL (Neon / Supabase) via SQLAlchemy 2.0 + psycopg v3 as the
production target, with seamless local SQLite fallback via DATABASE_URL.
"""
from __future__ import annotations

import csv
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from dotenv import load_dotenv
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    text,
)
from sqlalchemy.orm import Session, declarative_base, sessionmaker

logger = logging.getLogger(__name__)

# Load env file without overriding explicit process environment variables.
# Optional HF_ENV_FILE lets local dev target the isolated test branch cleanly
# without ever overwriting root .env (production credentials).
BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
_env_override = os.getenv("HF_ENV_FILE", "").strip()
if _env_override:
    _env_path = Path(_env_override)
    if not _env_path.is_absolute():
        _candidates = [Path.cwd() / _env_path, BACKEND_DIR / _env_path, REPO_ROOT / _env_path]
        _env_path = next((p.resolve() for p in _candidates if p.exists()), _candidates[0].resolve())
    if not _env_path.exists():
        raise FileNotFoundError(
            f"HF_ENV_FILE={_env_override!r} not found (refusing to silently fall back to .env)."
        )
    load_dotenv(_env_path, override=False)
load_dotenv(REPO_ROOT / ".env", override=False)
load_dotenv(BACKEND_DIR / ".env", override=False)

ADVISORY_LOCK_ID = 42004200
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", ""}


def normalize_database_url(url: str) -> str:
    """Convert postgres:// / postgresql:// -> postgresql+psycopg:// and enforce SSL on remote hosts."""
    cleaned = (url or "").strip()
    if not cleaned:
        return f"sqlite:///{(BACKEND_DIR / 'grievance_redressal_v2.db').as_posix()}"

    if cleaned.startswith("sqlite:"):
        return cleaned

    if cleaned.startswith("postgres://"):
        cleaned = "postgresql+psycopg://" + cleaned[len("postgres://") :]
    elif cleaned.startswith("postgresql://"):
        cleaned = "postgresql+psycopg://" + cleaned[len("postgresql://") :]

    parsed = urlparse(cleaned)
    if parsed.scheme.startswith("postgresql"):
        host = (parsed.hostname or "").lower()
        params = dict(parse_qsl(parsed.query, keep_blank_values=True))
        if host not in _LOCAL_HOSTS and "sslmode" not in params:
            params["sslmode"] = "require"
        new_query = urlencode(params)
        cleaned = urlunparse(parsed._replace(query=new_query))

    return cleaned


def resolve_data_dir() -> Path:
    raw = os.getenv("DATA_DIR", "../data")
    p = Path(raw)
    if not p.is_absolute():
        candidate = (BACKEND_DIR / p).resolve()
        if candidate.exists():
            return candidate
        return (REPO_ROOT / "data").resolve()
    return p


DATABASE_URL = normalize_database_url(os.getenv("DATABASE_URL", ""))
DATABASE_URL_DIRECT = normalize_database_url(os.getenv("DATABASE_URL_DIRECT") or os.getenv("DATABASE_URL", ""))
IS_SQLITE = DATABASE_URL.startswith("sqlite:")

_engine_kwargs: dict = {"future": True}
if IS_SQLITE:
    _engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
else:
    _engine_kwargs.update(
        pool_pre_ping=True,
        pool_recycle=int(os.getenv("DB_POOL_RECYCLE", "180")),
        pool_size=max(2, int(os.getenv("DB_POOL_SIZE", "10"))),
        max_overflow=max(0, int(os.getenv("DB_MAX_OVERFLOW", "20"))),
        pool_timeout=max(3, int(os.getenv("DB_POOL_TIMEOUT", "15"))),
        connect_args={
            "connect_timeout": max(3, int(os.getenv("DB_CONNECT_TIMEOUT", "10"))),
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 3,
        },
    )

engine = create_engine(DATABASE_URL, **_engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)
Base = declarative_base()


def utcnow() -> datetime:
    """Return UTC timestamp compatible with the active database dialect."""
    now = datetime.now(timezone.utc)
    return now.replace(tzinfo=None) if IS_SQLITE else now


def format_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class User(Base):
    """Stores Citizen & Staff accounts. Single identity authority across all 5 roles."""

    __tablename__ = "users"
    id = Column(Integer, primary_key=True, autoincrement=True)
    role = Column(String(20), nullable=False, index=True)  # CITIZEN | DUTY_OFFICER | SUPERVISOR | SENIOR_OFFICER | POLICY_ADMIN | (legacy OFFICER)
    mobile_number = Column(String(20), unique=True, nullable=True, index=True)
    email = Column(String(255), unique=True, nullable=True, index=True)
    name = Column(String(255), nullable=False)
    district = Column(String(100), nullable=False, default="Nanded")
    department_id = Column(String(32), nullable=True, index=True)
    taluka = Column(String(100), nullable=False, default="Nanded")
    salt = Column(String(64), nullable=False)            # Explicit 128-bit per-user random hex salt
    password_hash = Column(String(255), nullable=False)  # Salted + peppered bcrypt hash
    is_active = Column(Boolean, nullable=False, default=True)
    is_verified = Column(Boolean, nullable=False, default=True)
    mfa_enabled = Column(Boolean, nullable=False, default=False)
    mfa_secret = Column(String(255), nullable=True)
    session_version = Column(Integer, nullable=False, default=1)
    invited_by_user_id = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class CategoryMaster(Base):
    """Source-of-truth category rules."""

    __tablename__ = "grievance_category_master"
    category_id = Column(String, primary_key=True, index=True)
    category_name = Column(String, nullable=False)
    subcategory_name = Column(String, nullable=True)
    department_id = Column(String, nullable=False)
    department_name = Column(String, nullable=True)
    default_assignee = Column(String, nullable=True)
    sla_days = Column(Integer, default=3)
    sensitive = Column(Boolean, default=False)
    identity_hiding = Column(Boolean, default=False)
    default_priority = Column(String(20), default="MEDIUM")
    auto_resolve_eligible = Column(Boolean, default=True)
    policy_note = Column(Text, nullable=True)


class DepartmentDirectory(Base):
    """Routing directory D001-D020."""

    __tablename__ = "department_directory"
    id = Column(Integer, primary_key=True, autoincrement=True)
    department_id = Column(String, index=True)
    department_name = Column(String)
    service_scope = Column(String, nullable=True)
    taluka = Column(String, index=True)
    contact_email = Column(String, nullable=True)
    whatsapp_channel = Column(String, nullable=True)
    mock_webhook_url = Column(String, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)


class GrievanceTicket(Base):
    """Core ticket table aligned with docs/api.contract.md."""

    __tablename__ = "grievances"
    grievance_id = Column(String, primary_key=True, index=True)
    citizen_user_id = Column(Integer, nullable=True, index=True)
    citizen_name = Column(String, default="Anonymous Citizen")
    citizen_contact = Column(String, nullable=True)      # Prefixed with HIDDEN: for protected cases
    language = Column(String, default="English")
    raw_text = Column(Text, nullable=False)              # Masked for sensitive/identity-hiding cases
    masked_text = Column(Text, nullable=False)
    ai_summary = Column(Text, nullable=True)
    category_id = Column(String, index=True)
    department_id = Column(String, index=True)
    department = Column(String, nullable=True)
    assigned_officer = Column(String, nullable=True)
    assigned_to_user_id = Column(Integer, nullable=True, index=True)
    assigned_role = Column(String(32), nullable=True)
    assigned_at = Column(DateTime(timezone=True), nullable=True)
    has_conflict = Column(Boolean, nullable=False, default=False, index=True)
    conflict_reason = Column(Text, nullable=True)
    evidence_attempt_count = Column(Integer, nullable=False, default=0)
    max_evidence_attempts = Column(Integer, nullable=False, default=5)
    evidence_locked_for_user_id = Column(Integer, nullable=True)
    blocked_duty_officer_ids = Column(JSON, default=list)
    taluka = Column(String, index=True)
    locality = Column(String, nullable=True)             # Default "Unspecified"
    urgency = Column(String, default="Medium")
    priority = Column(String(20), default="MEDIUM", index=True)  # LOW | MEDIUM | HIGH | CRITICAL
    sentiment = Column(String, default="Neutral")
    priority_score = Column(Float, default=50.0)
    confidence = Column(Float, default=0.0)
    status = Column(String, default="OPEN", index=True)
    policy_gate_reason = Column(Text, nullable=True)
    suggested_sop = Column(Text, nullable=True)
    rag_evidence = Column(JSON, default=list)
    incident_cluster_id = Column(String, index=True, nullable=True)
    duplicate_count = Column(Integer, default=1)
    estimated_sla_hours = Column(Integer, nullable=True)
    sla_deadline = Column(DateTime(timezone=True), nullable=True)
    sla_breach_risk = Column(Boolean, default=False)
    sla_risk_reason = Column(Text, nullable=True)
    resolution_notes = Column(Text, default="")
    rag_indexed = Column(Boolean, default=False)
    rev = Column(Integer, nullable=False, default=1)
    repair_cycle = Column(Integer, nullable=False, default=1)
    site_reference = Column(String(120), nullable=True)
    policy_version = Column(String(16), nullable=False, default="V1")
    missing_fields_json = Column(JSON, default=list)
    answers_json = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow)

    # Extension 05: Silent Citizens & Poor Connectivity
    idempotency_key = Column(String(128), unique=True, nullable=True, index=True)
    last_synced_at = Column(DateTime(timezone=True), nullable=True)
    awaiting_citizen_reply = Column(Boolean, nullable=False, default=False, index=True)
    citizen_reply_requested_at = Column(DateTime(timezone=True), nullable=True)
    last_citizen_response_at = Column(DateTime(timezone=True), nullable=True)
    last_reminder_at = Column(DateTime(timezone=True), nullable=True)
    reminder_count = Column(Integer, nullable=False, default=0)
    needs_human_attention = Column(Boolean, nullable=False, default=False, index=True)
    escalation_reason = Column(Text, nullable=True)
    escalated_at = Column(DateTime(timezone=True), nullable=True)
    escalation_level = Column(Integer, nullable=False, default=0)
    escalation_owner_role = Column(String(32), nullable=False, default="DUTY_OFFICER")
    prior_sla_deadline = Column(DateTime(timezone=True), nullable=True)

    # Extension 06: Optional GPS & Resolution date for Recurring Hotspots
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)

    # Automatic Complaint Translation to English
    original_complaint_text = Column(Text, nullable=True)
    original_language = Column(String(32), nullable=True)
    translated_complaint_text = Column(Text, nullable=True)
    translation_status = Column(String(32), nullable=False, default="NOT_NEEDED")
    translation_provider = Column(String(64), nullable=False, default="none")

    # Global Supervisor & Intelligent Routing metadata
    ai_suggested_department = Column(String(255), nullable=True)
    ai_suggested_department_id = Column(String(32), nullable=True)
    ai_confidence = Column(Float, nullable=True)
    supervisor_queue_category = Column(String(48), nullable=True, index=True)
    routing_source = Column(String(48), nullable=True)
    pending_assignment = Column(Boolean, nullable=False, default=False, index=True)

    # E1 Individual Grievance Override & Rescheduling
    individual_override_active = Column(Boolean, nullable=False, default=False, index=True)
    override_deadline = Column(DateTime(timezone=True), nullable=True)
    override_sla_days = Column(Integer, nullable=True)
    override_field_specs_json = Column(JSON, default=dict)


class RagCase(Base):
    """Persistent resolved precedents for TF-IDF RAG."""

    __tablename__ = "rag_cases"
    grievance_id = Column(String, primary_key=True, index=True)
    category_id = Column(String, index=True)
    taluka = Column(String, index=True)
    complaint_text = Column(Text, nullable=False)
    resolution_text = Column(Text, nullable=False)
    resolution_days = Column(Float, default=3.0)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    """Immutable decision audit log (actor: AI_SYSTEM | HUMAN_OFFICER | CITIZEN_PORTAL)."""

    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    grievance_id = Column(String, index=True)
    action_type = Column(String)
    actor = Column(String, default="AI_SYSTEM")
    model = Column(String, default="gemini-2.5-flash")
    confidence = Column(Float, default=0.0)
    timestamp = Column(String, default=lambda: datetime.now(timezone.utc).isoformat())
    reasoning = Column(Text, nullable=False)


class WebhookLog(Base):
    """Outbound signed webhook delivery audit log."""

    __tablename__ = "webhook_logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    grievance_id = Column(String, index=True)
    event_type = Column(String)   # TICKET_SUBMITTED | TICKET_RESOLVED | TICKET_DISPUTED
    target_url = Column(String)
    channel = Column(String)      # WEBHOOK | WHATSAPP | EMAIL
    payload = Column(JSON)
    status_code = Column(Integer, default=0)
    delivery_status = Column(String(20), default="PENDING")  # SUCCESS | FAILED | SIMULATED
    response_body = Column(Text, nullable=True)
    attempt_count = Column(Integer, default=1)
    signature = Column(String(128), nullable=True)
    timestamp = Column(String, default=lambda: datetime.now(timezone.utc).isoformat())


# --- Account Lifecycle Tables (4 core ops for 5 roles) ---

class StaffInvitation(Base):
    """Single-use staff invitation (raw token stored ONLY as SHA-256 digest)."""

    __tablename__ = "staff_invitations"
    invitation_id = Column(String(64), primary_key=True, index=True)
    idempotency_key = Column(String(128), unique=True, nullable=True, index=True)
    contact_normalized = Column(String(255), nullable=False, index=True)
    inviter_user_id = Column(Integer, nullable=False, index=True)
    target_role = Column(String(32), nullable=False, index=True)
    district = Column(String(100), nullable=False, default="Nanded")
    department_id = Column(String(32), nullable=True)
    taluka = Column(String(100), nullable=True)
    token_digest = Column(String(64), unique=True, nullable=False, index=True)
    status = Column(String(24), nullable=False, default="PENDING", index=True)  # PENDING | ACCEPTED | REVOKED | EXPIRED
    expires_at = Column(DateTime(timezone=True), nullable=False)
    accepted_at = Column(DateTime(timezone=True), nullable=True)
    accepted_user_id = Column(Integer, nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    revoked_reason = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class StaffInvitationInbox(Base):
    """Private lab/demo mock inbox holding single-use activation/verification tokens. Never exposed publicly."""

    __tablename__ = "staff_invitation_inbox"
    id = Column(Integer, primary_key=True, autoincrement=True)
    recipient_contact = Column(String(255), nullable=False, index=True)
    purpose = Column(String(32), nullable=False)  # STAFF_INVITE | CITIZEN_VERIFY
    reference_id = Column(String(64), nullable=False, index=True)
    token_once = Column(String(128), nullable=False)  # Lab-only mock delivery; never logged or returned in API
    created_at = Column(DateTime(timezone=True), default=utcnow)


class ManagerAssignment(Base):
    """Audited reporting line assignment (separate from immutable `users.invited_by_user_id`)."""

    __tablename__ = "manager_assignments"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    manager_user_id = Column(Integer, nullable=True, index=True)
    role = Column(String(32), nullable=False)
    district = Column(String(100), nullable=False, default="Nanded")
    department_id = Column(String(32), nullable=True)
    taluka = Column(String(100), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    end_reason = Column(String(255), nullable=True)


class CitizenVerificationToken(Base):
    """Single-use citizen verification token digest."""

    __tablename__ = "citizen_verification_tokens"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    token_digest = Column(String(64), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class PasswordResetToken(Base):
    """Single-use password / PIN reset token digest (15 min TTL)."""

    __tablename__ = "password_reset_tokens"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    token_digest = Column(String(64), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class AccountAuditEvent(Base):
    """Redacted account lifecycle audit log (never stores passwords, raw tokens, or PII secrets)."""

    __tablename__ = "account_audit_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    event_type = Column(String(64), nullable=False, index=True)
    actor_user_id = Column(Integer, nullable=True, index=True)
    actor_label = Column(String(128), nullable=False, default="SYSTEM")
    target_user_id = Column(Integer, nullable=True, index=True)
    invitation_id = Column(String(64), nullable=True, index=True)
    detail = Column(Text, nullable=False, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)


class RateLimitBucket(Base):
    """Shared actor+IP+operation fixed-window rate limiter."""

    __tablename__ = "rate_limit_buckets"
    bucket_key = Column(String(255), primary_key=True)
    window_minute = Column(Integer, primary_key=True)
    count = Column(Integer, nullable=False, default=1)


# --- Draft, Private Attachment, Evidence & Manual Review Tables ---

class CitizenDraft(Base):
    """Citizen-owned (or guest client_token) draft supporting attachments before submission."""

    __tablename__ = "citizen_drafts"
    draft_id = Column(String(64), primary_key=True, index=True)
    citizen_user_id = Column(Integer, nullable=True, index=True)
    client_token = Column(String(128), nullable=True, index=True)
    language = Column(String(32), default="en")
    raw_text = Column(Text, nullable=False, default="")
    category_id = Column(String(64), nullable=True)
    custom_category = Column(String(255), default="")
    taluka = Column(String(100), nullable=False, default="Nanded")
    area_type = Column(String(32), default="")
    locality = Column(String(255), nullable=False, default="Unspecified")
    answers_json = Column(JSON, default=dict)
    attachment_meta_json = Column(JSON, default=dict)
    status = Column(String(24), nullable=False, default="SAVED", index=True)  # SAVED | SUBMITTED
    submitted_grievance_id = Column(String(64), nullable=True, index=True)
    rev = Column(Integer, nullable=False, default=1)
    last_saved_at = Column(DateTime(timezone=True), default=utcnow)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow)


class Attachment(Base):
    """Private quarantined image metadata. Strictly one owning draft OR case."""

    __tablename__ = "attachments"
    attachment_id = Column(String(64), primary_key=True, index=True)
    idempotency_key = Column(String(128), unique=True, nullable=True, index=True)
    draft_id = Column(String(64), nullable=True, index=True)
    grievance_id = Column(String(64), nullable=True, index=True)
    task_id = Column(String(64), nullable=True, index=True)
    uploader_user_id = Column(Integer, nullable=False, index=True)
    uploader_role = Column(String(32), nullable=False)
    purpose = Column(String(16), nullable=False)  # ISSUE | BEFORE | AFTER
    object_key = Column(String(255), unique=True, nullable=False)
    preview_object_key = Column(String(255), nullable=True)
    validated_mime = Column(String(32), nullable=False)
    width = Column(Integer, nullable=False, default=0)
    height = Column(Integer, nullable=False, default=0)
    byte_size = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False, index=True)
    scan_status = Column(String(24), nullable=False, default="QUARANTINED", index=True)  # QUARANTINED | CLEAN | REJECTED
    scan_reason = Column(String(255), nullable=True)
    uploaded_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    captured_at = Column(DateTime(timezone=True), nullable=True)
    # Restricted coordinates (NEVER returned in previews, citizen timelines, prompts, or logs)
    restricted_lat = Column(Float, nullable=True)
    restricted_lon = Column(Float, nullable=True)
    restricted_accuracy_m = Column(Float, nullable=True)
    location_reference = Column(String(120), nullable=True)
    landmark_confirmed = Column(Boolean, nullable=False, default=False)
    repair_cycle = Column(Integer, nullable=False, default=1)
    retention_state = Column(String(24), nullable=False, default="ACTIVE")  # ACTIVE | ARCHIVED | PURGED


class EvidenceSubmission(Base):
    """Linked repair proof bundle awaiting independent manual human review."""

    __tablename__ = "evidence_submissions"
    evidence_id = Column(String(64), primary_key=True, index=True)
    grievance_id = Column(String(64), nullable=False, index=True)
    task_id = Column(String(64), nullable=True, index=True)
    submitted_by_user_id = Column(Integer, nullable=False, index=True)
    repair_cycle = Column(Integer, nullable=False, default=1)
    evidence_mode = Column(String(24), nullable=False, default="before_after")  # before_after | officer_note | legacy
    baseline_attachment_id = Column(String(64), nullable=True)
    after_attachment_id = Column(String(64), nullable=True)
    work_note = Column(Text, nullable=False, default="")
    landmark_confirmed = Column(Boolean, nullable=False, default=False)
    uncertainty_flags = Column(JSON, default=list)
    review_decision = Column(String(24), nullable=False, default="PENDING", index=True)  # PENDING | APPROVED | REJECTED | NEEDS_MORE_EVIDENCE
    reviewer_user_id = Column(Integer, nullable=True)
    review_reason = Column(Text, nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    # Reserved future visual verification record (ALWAYS NOT_RUN in this pass; zero AI calls)
    ai_assessment_status = Column(String(24), nullable=False, default="NOT_RUN")
    ai_evidence_ids = Column(JSON, default=list)
    ai_uncertainty = Column(Text, nullable=True)
    ai_model_version = Column(String(64), nullable=True)
    ai_findings = Column(JSON, default=list)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class EvidenceReviewHistory(Base):
    """Append-only history preserving every past manual review decision."""

    __tablename__ = "evidence_review_history"
    id = Column(Integer, primary_key=True, autoincrement=True)
    evidence_id = Column(String(64), nullable=False, index=True)
    grievance_id = Column(String(64), nullable=False, index=True)
    reviewer_user_id = Column(Integer, nullable=False)
    decision = Column(String(24), nullable=False)  # APPROVED | REJECTED | NEEDS_MORE_EVIDENCE
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


# --- Policy Admin Snapshot, Rejection & Impact Tables (Single Schema V1-V4) ---

class PolicySnapshot(Base):
    """Immutable version-scoped policy snapshot (V1..V4). Never duplicated across tables."""

    __tablename__ = "policy_snapshots"
    version_id = Column(String(8), primary_key=True)  # V1 | V2 | V3 | V4
    version_num = Column(Integer, unique=True, nullable=False)
    content_digest = Column(String(64), unique=True, nullable=False)
    is_active = Column(Boolean, nullable=False, default=False, index=True)
    snapshot_json = Column(JSON, nullable=False)  # {departments, fields, categories, local_rules}
    activated_by_user_id = Column(Integer, nullable=True)
    activated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class PolicyRejectionLog(Base):
    """Immutable audit log of invalid policy snapshot uploads."""

    __tablename__ = "policy_rejection_logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    version_id = Column(String(8), nullable=False, index=True)
    actor_user_id = Column(Integer, nullable=True)
    errors_json = Column(JSON, nullable=False)  # list[{file, row, cause}]
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class PolicyImpactLog(Base):
    """Affected grievance audit record produced on each policy activation (no PII/raw text)."""

    __tablename__ = "policy_impact_logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    grievance_id = Column(String(64), nullable=False, index=True)
    from_version = Column(String(8), nullable=False)
    to_version = Column(String(8), nullable=False, index=True)
    old_department = Column(String(255), nullable=True)
    new_department = Column(String(255), nullable=True)
    old_sla_deadline = Column(DateTime(timezone=True), nullable=True)
    new_sla_deadline = Column(DateTime(timezone=True), nullable=True)
    missing_fields_json = Column(JSON, default=list)
    review_required = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


# --- Extension 05 & 06 Tables ---

class FollowUpMessage(Base):
    """Extension 05: Officer follow-up requests & citizen replies."""

    __tablename__ = "follow_up_messages"
    id = Column(Integer, primary_key=True, autoincrement=True)
    grievance_id = Column(String, nullable=False, index=True)
    sender_role = Column(String(20), nullable=False)  # OFFICER | CITIZEN
    sender_id = Column(Integer, nullable=True)
    message_type = Column(String(32), nullable=False, default="INFO_REQUEST")  # INFO_REQUEST | RESOLUTION_UPDATE | CITIZEN_REPLY
    message_text = Column(Text, nullable=False)
    requires_response = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class ReminderLog(Base):
    """Extension 05: Configurable reminder delivery audit log."""

    __tablename__ = "reminder_logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    grievance_id = Column(String, nullable=False, index=True)
    reminder_number = Column(Integer, nullable=False, default=1)
    channel = Column(String(20), nullable=False, default="IN_APP")  # IN_APP | WEBHOOK
    status = Column(String(20), nullable=False, default="SENT")
    interval_hours = Column(Integer, nullable=False, default=24)
    message = Column(Text, nullable=False)
    sent_at = Column(DateTime(timezone=True), default=utcnow)


class InAppNotification(Base):
    """Extension 05: In-app notifications for citizen reminders, follow-ups, and escalations."""

    __tablename__ = "in_app_notifications"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    grievance_id = Column(String, nullable=False, index=True)
    notif_type = Column(String(32), nullable=False, default="REMINDER")  # REMINDER | FOLLOW_UP | ESCALATION
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    is_read = Column(Boolean, nullable=False, default=False, index=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class EscalationEvent(Base):
    """Extension 05: Idempotent escalation records separating silence from urgency."""

    __tablename__ = "escalation_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    grievance_id = Column(String, nullable=False, index=True)
    trigger_key = Column(String(160), unique=True, nullable=False, index=True)
    reason_code = Column(String(48), nullable=False)  # EMERGENCY_SAFETY | URGENT_PENDING | SILENT_URGENT | OVERDUE_SLA | SILENT_LONG_WAIT | MANUAL
    reason_detail = Column(Text, nullable=False)
    priority_at_trigger = Column(String(20), nullable=False, default="MEDIUM")
    escalated_by = Column(String(32), nullable=False, default="SYSTEM")  # SYSTEM | HUMAN_OFFICER
    created_at = Column(DateTime(timezone=True), default=utcnow)


class HotspotCluster(Base):
    """Extension 06: Single-incident bursts vs recurring infrastructure hotspots & root-cause review."""

    __tablename__ = "hotspot_clusters"
    hotspot_id = Column(String(96), primary_key=True, index=True)
    data_scope = Column(String(24), nullable=False, default="PRODUCTION", index=True)  # PRODUCTION | DEMO_A | DEMO_B
    taluka = Column(String(100), nullable=False, index=True)
    locality = Column(String(255), nullable=False, index=True)
    category_id = Column(String(64), nullable=False, index=True)
    category_name = Column(String(255), nullable=False, default="")
    center_lat = Column(Float, nullable=True)
    center_lon = Column(Float, nullable=True)
    pattern_type = Column(String(32), nullable=False, index=True)  # SINGLE_INCIDENT | RECURRING_HOTSPOT | INSUFFICIENT_DATA
    report_count = Column(Integer, nullable=False, default=1)
    distinct_incident_count = Column(Integer, nullable=False, default=1)
    repair_cycles = Column(Integer, nullable=False, default=0)
    first_incident_date = Column(String(64), nullable=True)
    last_incident_date = Column(String(64), nullable=True)
    span_days = Column(Integer, nullable=False, default=0)
    evidence_strength = Column(String(24), nullable=False, default="INSUFFICIENT", index=True)  # STRONG | POSSIBLE | INSUFFICIENT
    evidence_strength_label = Column(String(64), nullable=False, default="Insufficient evidence")
    ranking_score = Column(Float, nullable=False, default=0.0, index=True)
    incidents_json = Column(JSON, default=list)
    case_ids_json = Column(JSON, default=list)
    grouping_reasons_json = Column(JSON, default=list)
    uncertainty_notes_json = Column(JSON, default=list)
    ai_source = Column(String(64), nullable=False, default="deterministic_fallback")
    ai_possible_causes_json = Column(JSON, default=list)
    ai_explanation = Column(Text, default="")
    ai_disclaimer = Column(
        Text,
        default="These are possible causes based on historical complaint patterns, not confirmed engineering conclusions. Field inspection is required.",
    )
    recommendation_text = Column(Text, default="")
    suggested_inspection_area = Column(Text, default="")
    review_priority = Column(String(20), nullable=False, default="MEDIUM")  # HIGH | MEDIUM | LOW
    inspection_status = Column(String(32), nullable=False, default="PENDING_REVIEW", index=True)  # PENDING_REVIEW | APPROVED | REJECTED | MODIFIED | ASSIGNED | COMPLETED
    assigned_inspector = Column(String(255), nullable=True)
    inspection_findings = Column(Text, default="")
    officer_notes = Column(Text, default="")
    reviewed_by = Column(Integer, nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow)


# --- Extension 03: Department Dependencies & Hand-off Loops ---

class DepartmentTask(Base):
    """Multi-department linked task connected to a parent grievance."""

    __tablename__ = "department_tasks"
    task_id = Column(String(64), primary_key=True, index=True)
    grievance_id = Column(String(64), nullable=False, index=True)
    data_scope = Column(String(24), nullable=False, default="PRODUCTION", index=True)  # PRODUCTION | DEMO_A | DEMO_B
    title = Column(String(255), nullable=False)
    description = Column(Text, default="")
    department_id = Column(String(64), nullable=False, index=True)
    department_name = Column(String(255), nullable=False)
    assigned_officer_id = Column(Integer, nullable=True, index=True)
    assigned_officer_name = Column(String(255), nullable=True)
    priority = Column(String(20), nullable=False, default="MEDIUM")  # CRITICAL | HIGH | MEDIUM | LOW
    is_mandatory = Column(Boolean, nullable=False, default=True)
    status = Column(String(24), nullable=False, default="READY", index=True)  # PENDING | READY | IN_PROGRESS | BLOCKED | ON_HOLD | COMPLETED | REJECTED | ESCALATED
    has_meaningful_progress = Column(Boolean, nullable=False, default=False)
    progress_notes = Column(Text, default="")
    transfer_blocked = Column(Boolean, nullable=False, default=False)
    loop_flagged = Column(Boolean, nullable=False, default=False, index=True)
    escalation_owner_id = Column(Integer, nullable=True, index=True)
    escalation_owner_name = Column(String(255), nullable=True)
    deadline = Column(DateTime(timezone=True), nullable=True)
    relative_deadline_hours = Column(Integer, nullable=True)
    verification_status = Column(String(32), nullable=False, default="UNVERIFIED", index=True)  # UNVERIFIED | PENDING_VERIFICATION | VERIFIED | REJECTED
    verification_reason = Column(Text, default="")
    submitted_for_verification_by_id = Column(Integer, nullable=True)
    verified_by_id = Column(Integer, nullable=True)
    verified_by_name = Column(String(255), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    completion_remarks = Column(Text, default="")
    readiness_condition = Column(Text, nullable=True)
    readiness_confirmed = Column(Boolean, nullable=False, default=False)
    readiness_confirmed_by_id = Column(Integer, nullable=True)
    readiness_confirmed_by_name = Column(String(255), nullable=True)
    readiness_confirmed_at = Column(DateTime(timezone=True), nullable=True)
    needs_review = Column(Boolean, nullable=False, default=False)
    pending_assignment = Column(Boolean, nullable=False, default=False)
    assigned_at = Column(DateTime(timezone=True), nullable=True)
    unlocked_at = Column(DateTime(timezone=True), nullable=True)
    assignment_notified_at = Column(DateTime(timezone=True), nullable=True)
    sla_breach_notified_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow)


class TaskDependency(Base):
    """Directed edge: `task_id` (child) cannot start until `depends_on_task_id` (prerequisite) is COMPLETED."""

    __tablename__ = "task_dependencies"
    __table_args__ = (
        UniqueConstraint("task_id", "depends_on_task_id", name="uq_task_dependency_edge"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(String(64), nullable=False, index=True)
    depends_on_task_id = Column(String(64), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class TaskTransferHistory(Base):
    """Immutable department transfer & ownership history for loop detection."""

    __tablename__ = "task_transfer_history"
    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(String(64), nullable=False, index=True)
    grievance_id = Column(String(64), nullable=False, index=True)
    from_department_id = Column(String(64), nullable=False)
    from_department_name = Column(String(255), nullable=False)
    to_department_id = Column(String(64), nullable=False)
    to_department_name = Column(String(255), nullable=False)
    from_officer_id = Column(Integer, nullable=True)
    from_officer_name = Column(String(255), nullable=True)
    to_officer_id = Column(Integer, nullable=True)
    to_officer_name = Column(String(255), nullable=True)
    transferred_by_id = Column(Integer, nullable=True)
    transferred_by_name = Column(String(255), nullable=False, default="Officer")
    reason = Column(Text, nullable=False)
    progress_notes = Column(Text, default="")
    meaningful_progress = Column(Boolean, nullable=False, default=False)
    contributed_to_loop = Column(Boolean, nullable=False, default=False)
    senior_decision = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class TaskStatusHistory(Base):
    """Immutable task status, verification & deadline transition audit trail."""

    __tablename__ = "task_status_history"
    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(String(64), nullable=False, index=True)
    grievance_id = Column(String(64), nullable=True, index=True)
    event_type = Column(String(48), nullable=False, default="STATUS_CHANGED", index=True)
    from_status = Column(String(24), nullable=True)
    to_status = Column(String(24), nullable=False)
    changed_by_id = Column(Integer, nullable=True)
    changed_by_name = Column(String(255), nullable=False, default="SYSTEM")
    reason = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)


class TaskEscalation(Base):
    """Senior-officer escalation record for unchanged-task hand-off loops."""

    __tablename__ = "task_escalations"
    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(String(64), nullable=False, index=True)
    grievance_id = Column(String(64), nullable=False, index=True)
    trigger_key = Column(String(160), unique=True, nullable=False, index=True)
    reason_code = Column(String(48), nullable=False, default="HANDOFF_LOOP")
    reason_detail = Column(Text, nullable=False)
    departments_involved_json = Column(JSON, default=list)
    transfer_count = Column(Integer, nullable=False, default=0)
    escalation_owner_id = Column(Integer, nullable=True)
    escalation_owner_name = Column(String(255), nullable=True)
    status = Column(String(24), nullable=False, default="OPEN", index=True)  # OPEN | RESOLVED
    resolution_decision = Column(Text, nullable=True)
    assigned_department_id = Column(String(64), nullable=True)
    assigned_officer_name = Column(String(255), nullable=True)
    override_reason = Column(Text, nullable=True)
    resolved_by_id = Column(Integer, nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class SecurityEvent(Base):
    """Extension 02: Append-only security & prompt-injection event audit log (never stores secrets/PII)."""

    __tablename__ = "security_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    event_type = Column(String(64), nullable=False, index=True)
    data_scope = Column(String(24), nullable=False, default="PRODUCTION", index=True)
    grievance_id = Column(String(64), nullable=True, index=True)
    actor_user_id = Column(Integer, nullable=True, index=True)
    actor_role = Column(String(32), nullable=False, default="ANONYMOUS")
    blocked_action = Column(String(128), nullable=False)
    detection_categories = Column(JSON, default=list)
    severity = Column(String(20), nullable=False, default="MEDIUM")
    outcome = Column(String(64), nullable=False, default="BLOCKED_AND_IGNORED")
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class AssignmentHistory(Base):
    """Immutable audit trail of all auto, manual, conflict, replacement & escalation assignments."""

    __tablename__ = "assignment_history"
    id = Column(Integer, primary_key=True, autoincrement=True)
    grievance_id = Column(String(64), nullable=False, index=True)
    task_id = Column(String(64), nullable=True, index=True)
    event_type = Column(String(48), nullable=False, index=True)
    from_department_id = Column(String(32), nullable=True)
    to_department_id = Column(String(32), nullable=True)
    from_user_id = Column(Integer, nullable=True)
    to_user_id = Column(Integer, nullable=True)
    from_label = Column(String(255), nullable=True)
    to_label = Column(String(255), nullable=True)
    actor_user_id = Column(Integer, nullable=True)
    actor_role = Column(String(32), nullable=True)
    actor_label = Column(String(255), nullable=True)
    reason = Column(Text, nullable=True)
    ai_suggested_department_id = Column(String(32), nullable=True)
    ai_confidence = Column(Float, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class GrievanceOverrideHistory(Base):
    """Append-only history of E1 individual grievance & bulk live policy overrides."""

    __tablename__ = "grievance_override_history"
    id = Column(Integer, primary_key=True, autoincrement=True)
    grievance_id = Column(String(64), nullable=False, index=True)
    admin_user_id = Column(Integer, nullable=True)
    admin_email = Column(String(255), nullable=True)
    scope = Column(String(32), nullable=False, default="GRIEVANCE")
    idempotency_key = Column(String(128), unique=True, nullable=True, index=True)
    previous_values_json = Column(JSON, default=dict)
    updated_values_json = Column(JSON, default=dict)
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _parse_bool(val: object, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    s = str(val or "").strip().lower()
    if s in {"true", "1", "yes", "y"}:
        return True
    if s in {"false", "0", "no", "n"}:
        return False
    return default


def _parse_int(val: object, default: int = 3) -> int:
    try:
        return int(float(str(val).strip()))
    except (TypeError, ValueError):
        return default


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        logger.warning("Seed CSV not found: %s", path)
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _seed_categories(db: Session, data_dir: Path) -> int:
    if db.query(CategoryMaster).count() > 0:
        return 0
    rows = _read_csv_rows(data_dir / "grievance_category_master.csv")
    added = 0
    for r in rows:
        cid = (r.get("category_id") or "").strip()
        if not cid:
            continue
        db.add(
            CategoryMaster(
                category_id=cid,
                category_name=(r.get("category") or r.get("category_name") or "").strip(),
                subcategory_name=(r.get("subcategory") or r.get("subcategory_name") or "").strip() or None,
                department_id=(r.get("responsible_department_id") or r.get("department_id") or "").strip(),
                department_name=(r.get("responsible_department") or r.get("department_name") or "").strip() or None,
                default_assignee=(r.get("default_assignee") or "").strip() or None,
                sla_days=_parse_int(r.get("sla_days"), 3),
                sensitive=_parse_bool(r.get("sensitive"), False),
                identity_hiding=_parse_bool(r.get("identity_hiding"), False),
                default_priority=(r.get("default_priority") or "MEDIUM").strip().upper(),
                auto_resolve_eligible=_parse_bool(r.get("auto_resolution_allowed"), True),
                policy_note=(r.get("policy_note") or "").strip() or None,
            )
        )
        added += 1
    db.commit()
    return added


def _seed_departments(db: Session, data_dir: Path) -> int:
    if db.query(DepartmentDirectory).count() > 0:
        return 0
    default_webhook = os.getenv(
        "DEFAULT_MOCK_WEBHOOK_URL", "http://127.0.0.1:8000/api/mock-webhook-receiver"
    )
    rows = _read_csv_rows(data_dir / "department_directory.csv")
    added = 0
    for r in rows:
        did = (r.get("department_id") or "").strip()
        if not did:
            continue
        db.add(
            DepartmentDirectory(
                department_id=did,
                department_name=(r.get("department_name") or "").strip(),
                service_scope=(r.get("service_scope") or "").strip() or None,
                taluka="District-wide",
                contact_email=(r.get("contact_email_demo") or r.get("contact_email") or "").strip() or None,
                whatsapp_channel=(r.get("contact_channel") or "Mock WhatsApp").strip(),
                mock_webhook_url=default_webhook,
            )
        )
        added += 1
    db.commit()
    return added


def _seed_users(db: Session, data_dir: Path) -> int:
    if db.query(User).count() > 0:
        return 0
    from app.security import generate_salt, hash_secret

    rows = _read_csv_rows(data_dir / "users_auth.csv")
    seen_mobiles: set[str] = set()
    seen_emails: set[str] = set()
    added = 0
    for r in rows:
        role = (r.get("role") or "CITIZEN").strip().upper()
        mobile = (r.get("mobile_number") or "").strip() or None
        email = (r.get("email") or "").strip().lower() or None
        secret = (r.get("secret") or "").strip()
        if not secret:
            continue
        if mobile and mobile in seen_mobiles:
            continue
        if email and email in seen_emails:
            continue
        salt = generate_salt()
        db.add(
            User(
                role=role,
                mobile_number=mobile,
                email=email,
                name=(r.get("name") or "User").strip(),
                taluka=(r.get("taluka") or "Nanded").strip() or "Nanded",
                salt=salt,
                password_hash=hash_secret(secret, salt),
                is_active=True,
            )
        )
        if mobile:
            seen_mobiles.add(mobile)
        if email:
            seen_emails.add(email)
        added += 1
    db.commit()
    return added


def _seed_rag_cases(db: Session, data_dir: Path) -> int:
    if db.query(RagCase).count() > 0:
        return 0
    rows = _read_csv_rows(data_dir / "mock_grievance_history.csv")
    batch: list[RagCase] = []
    for r in rows:
        gid = (r.get("grievance_id") or "").strip()
        complaint = (r.get("complaint_text") or "").strip()
        if not gid or not complaint:
            continue
        resolution = (r.get("resolution_text") or "").strip()
        if not resolution:
            # Skip unresolved rows? Keep them if they carry resolution_text,
            # otherwise fall back to status note so history patterns stay available.
            status = (r.get("status") or "In Progress").strip()
            resolution = f"Historical record ({status}). Standard departmental SOP applied."
        res_days = float(_parse_int(r.get("sla_days"), 3))
        sub_s = (r.get("submission_date") or "").strip()
        res_s = (r.get("resolution_date") or "").strip()
        if sub_s and res_s:
            try:
                d1 = datetime.strptime(sub_s[:10], "%Y-%m-%d")
                d2 = datetime.strptime(res_s[:10], "%Y-%m-%d")
                diff = (d2 - d1).days
                if diff >= 0:
                    res_days = float(max(diff, 1))
            except ValueError:
                pass
        batch.append(
            RagCase(
                grievance_id=gid,
                category_id=(r.get("category_id") or "").strip(),
                taluka=(r.get("broad_location_taluka") or r.get("taluka") or "Nanded").strip(),
                complaint_text=complaint,
                resolution_text=resolution,
                resolution_days=res_days,
            )
        )
    if batch:
        db.add_all(batch)
        db.commit()
    return len(batch)


def _ensure_grievance_columns() -> None:
    """Safely add Extension 05 columns to pre-existing `grievances` tables without data loss."""
    col_defs = [
        ("idempotency_key", "VARCHAR(128)"),
        ("last_synced_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("awaiting_citizen_reply", "BOOLEAN NOT NULL DEFAULT FALSE" if not IS_SQLITE else "BOOLEAN NOT NULL DEFAULT 0"),
        ("citizen_reply_requested_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("last_citizen_response_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("last_reminder_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("reminder_count", "INTEGER NOT NULL DEFAULT 0"),
        ("needs_human_attention", "BOOLEAN NOT NULL DEFAULT FALSE" if not IS_SQLITE else "BOOLEAN NOT NULL DEFAULT 0"),
        ("escalation_reason", "TEXT"),
        ("escalated_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("latitude", "FLOAT" if not IS_SQLITE else "REAL"),
        ("longitude", "FLOAT" if not IS_SQLITE else "REAL"),
        ("resolved_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("rev", "INTEGER NOT NULL DEFAULT 1"),
        ("repair_cycle", "INTEGER NOT NULL DEFAULT 1"),
        ("site_reference", "VARCHAR(120)"),
        ("policy_version", "VARCHAR(16) DEFAULT 'V1'"),
        ("missing_fields_json", "JSON" if not IS_SQLITE else "TEXT"),
        ("answers_json", "JSON" if not IS_SQLITE else "TEXT"),
        ("escalation_level", "INTEGER NOT NULL DEFAULT 0"),
        ("escalation_owner_role", "VARCHAR(32) NOT NULL DEFAULT 'DUTY_OFFICER'"),
        ("prior_sla_deadline", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("assigned_to_user_id", "INTEGER"),
        ("original_complaint_text", "TEXT"),
        ("original_language", "VARCHAR(32)"),
        ("translated_complaint_text", "TEXT"),
        ("translation_status", "VARCHAR(32) NOT NULL DEFAULT 'NOT_NEEDED'"),
        ("translation_provider", "VARCHAR(64) NOT NULL DEFAULT 'none'"),
        ("assigned_role", "VARCHAR(32)"),
        ("assigned_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("has_conflict", "BOOLEAN NOT NULL DEFAULT FALSE" if not IS_SQLITE else "BOOLEAN NOT NULL DEFAULT 0"),
        ("conflict_reason", "TEXT"),
        ("evidence_attempt_count", "INTEGER NOT NULL DEFAULT 0"),
        ("max_evidence_attempts", "INTEGER NOT NULL DEFAULT 5"),
        ("evidence_locked_for_user_id", "INTEGER"),
        ("blocked_duty_officer_ids", "JSON" if not IS_SQLITE else "TEXT"),
        ("ai_suggested_department", "VARCHAR(255)"),
        ("ai_suggested_department_id", "VARCHAR(32)"),
        ("ai_confidence", "FLOAT" if not IS_SQLITE else "REAL"),
        ("supervisor_queue_category", "VARCHAR(48)"),
        ("routing_source", "VARCHAR(48)"),
        ("pending_assignment", "BOOLEAN NOT NULL DEFAULT FALSE" if not IS_SQLITE else "BOOLEAN NOT NULL DEFAULT 0"),
        ("individual_override_active", "BOOLEAN NOT NULL DEFAULT FALSE" if not IS_SQLITE else "BOOLEAN NOT NULL DEFAULT 0"),
        ("override_deadline", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("override_sla_days", "INTEGER"),
        ("override_field_specs_json", "JSON" if not IS_SQLITE else "TEXT"),
    ]
    with engine.begin() as conn:
        if IS_SQLITE:
            existing = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(grievances)")).fetchall()
            }
            for col_name, col_type in col_defs:
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE grievances ADD COLUMN {col_name} {col_type}"))
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_grievances_idempotency_key ON grievances (idempotency_key)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_grievances_assigned_to_user_id ON grievances (assigned_to_user_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_grievances_has_conflict ON grievances (has_conflict)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_grievances_sup_queue_cat ON grievances (supervisor_queue_category)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_grievances_pending_assignment ON grievances (pending_assignment)"))
        else:
            for col_name, col_type in col_defs:
                conn.execute(text(f"ALTER TABLE grievances ADD COLUMN IF NOT EXISTS {col_name} {col_type}"))
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_grievances_idempotency_key ON grievances (idempotency_key)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_grievances_assigned_to_user_id ON grievances (assigned_to_user_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_grievances_has_conflict ON grievances (has_conflict)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_grievances_sup_queue_cat ON grievances (supervisor_queue_category)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_grievances_pending_assignment ON grievances (pending_assignment)"))


def _ensure_department_columns() -> None:
    """Safely add `is_active` column to `department_directory`."""
    col_type = "BOOLEAN NOT NULL DEFAULT FALSE" if False else ("BOOLEAN NOT NULL DEFAULT 1" if IS_SQLITE else "BOOLEAN NOT NULL DEFAULT TRUE")
    with engine.begin() as conn:
        if IS_SQLITE:
            existing = {row[1] for row in conn.execute(text("PRAGMA table_info(department_directory)")).fetchall()}
            if "is_active" not in existing:
                conn.execute(text(f"ALTER TABLE department_directory ADD COLUMN is_active {col_type}"))
        else:
            conn.execute(text(f"ALTER TABLE department_directory ADD COLUMN IF NOT EXISTS is_active {col_type}"))


def ensure_global_supervisor_unique_index() -> bool:
    """Enforce DB-level single active global SUPERVISOR partial unique index.

    Returns True if the unique index is in place, False if >1 active supervisors
    already exist (requiring safe Admin-controlled migration first).
    """
    active_cond = "role = 'SUPERVISOR' AND is_active = 1" if IS_SQLITE else "role = 'SUPERVISOR' AND is_active = TRUE"
    with engine.begin() as conn:
        count = conn.execute(text(f"SELECT COUNT(*) FROM users WHERE {active_cond}")).scalar() or 0
        if count > 1:
            logger.warning(
                "Found %d active SUPERVISOR accounts; skipping unique index creation until Admin runs "
                "/api/admin/global-supervisor/migrate so no user or complaint history is lost.",
                count,
            )
            return False
        conn.execute(
            text(
                f"CREATE UNIQUE INDEX IF NOT EXISTS uq_single_active_global_supervisor "
                f"ON users (role) WHERE {active_cond}"
            )
        )
        return True


def _ensure_draft_columns() -> None:
    """Safely add Extension 05 columns to pre-existing `citizen_drafts` tables without data loss."""
    col_defs = [
        ("client_token", "VARCHAR(128)"),
        ("language", "VARCHAR(32) DEFAULT 'en'"),
        ("custom_category", "VARCHAR(255) DEFAULT ''"),
        ("area_type", "VARCHAR(32) DEFAULT ''"),
        ("attachment_meta_json", "JSON" if not IS_SQLITE else "TEXT"),
        ("last_saved_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
    ]
    with engine.begin() as conn:
        if IS_SQLITE:
            existing = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(citizen_drafts)")).fetchall()
            }
            for col_name, col_type in col_defs:
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE citizen_drafts ADD COLUMN {col_name} {col_type}"))
        else:
            for col_name, col_type in col_defs:
                conn.execute(text(f"ALTER TABLE citizen_drafts ADD COLUMN IF NOT EXISTS {col_name} {col_type}"))
            conn.execute(text("ALTER TABLE citizen_drafts ALTER COLUMN citizen_user_id DROP NOT NULL"))


def _ensure_user_columns() -> None:
    """Safely add newer remote account-lifecycle columns to pre-existing `users` tables."""
    col_defs = [
        ("district", "VARCHAR(100) NOT NULL DEFAULT 'Nanded'"),
        ("department_id", "VARCHAR(32)"),
        ("is_verified", "BOOLEAN NOT NULL DEFAULT FALSE" if not IS_SQLITE else "BOOLEAN NOT NULL DEFAULT 0"),
        ("mfa_enabled", "BOOLEAN NOT NULL DEFAULT FALSE" if not IS_SQLITE else "BOOLEAN NOT NULL DEFAULT 0"),
        ("mfa_secret", "VARCHAR(255)"),
        ("session_version", "INTEGER NOT NULL DEFAULT 1"),
        ("invited_by_user_id", "INTEGER"),
    ]
    with engine.begin() as conn:
        if IS_SQLITE:
            existing = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()
            }
            for col_name, col_type in col_defs:
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN {col_name} {col_type}"))
        else:
            for col_name, col_type in col_defs:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN IF NOT EXISTS {col_name} {col_type}"))


def _ensure_task_columns() -> None:
    """Safely add Extension 03 verification, deadline & audit columns/indexes without data loss."""
    col_defs = [
        ("relative_deadline_hours", "INTEGER"),
        ("verification_status", "VARCHAR(32) NOT NULL DEFAULT 'UNVERIFIED'"),
        ("verification_reason", "TEXT DEFAULT ''"),
        ("submitted_for_verification_by_id", "INTEGER"),
        ("verified_by_id", "INTEGER"),
        ("verified_by_name", "VARCHAR(255)"),
        ("verified_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("readiness_condition", "TEXT"),
        ("readiness_confirmed", "BOOLEAN NOT NULL DEFAULT 0" if IS_SQLITE else "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("readiness_confirmed_by_id", "INTEGER"),
        ("readiness_confirmed_by_name", "VARCHAR(255)"),
        ("readiness_confirmed_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("needs_review", "BOOLEAN NOT NULL DEFAULT 0" if IS_SQLITE else "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("pending_assignment", "BOOLEAN NOT NULL DEFAULT 0" if IS_SQLITE else "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("assigned_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("unlocked_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("assignment_notified_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("sla_breach_notified_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
    ]
    hist_cols = [
        ("grievance_id", "VARCHAR(64)"),
        ("event_type", "VARCHAR(48) NOT NULL DEFAULT 'STATUS_CHANGED'"),
    ]
    with engine.begin() as conn:
        if IS_SQLITE:
            existing = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(department_tasks)")).fetchall()
            }
            for col_name, col_type in col_defs:
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE department_tasks ADD COLUMN {col_name} {col_type}"))
            conn.execute(text("UPDATE department_tasks SET verification_status = 'VERIFIED' WHERE status = 'COMPLETED' AND verification_status = 'UNVERIFIED'"))
            existing_h = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(task_status_history)")).fetchall()
            }
            for col_name, col_type in hist_cols:
                if col_name not in existing_h:
                    conn.execute(text(f"ALTER TABLE task_status_history ADD COLUMN {col_name} {col_type}"))
        else:
            for col_name, col_type in col_defs:
                conn.execute(text(f"ALTER TABLE department_tasks ADD COLUMN IF NOT EXISTS {col_name} {col_type}"))
            conn.execute(text("UPDATE department_tasks SET verification_status = 'VERIFIED' WHERE status = 'COMPLETED' AND verification_status = 'UNVERIFIED'"))
            for col_name, col_type in hist_cols:
                conn.execute(text(f"ALTER TABLE task_status_history ADD COLUMN IF NOT EXISTS {col_name} {col_type}"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_department_tasks_verification_status ON department_tasks (verification_status)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_task_status_history_grievance_id ON task_status_history (grievance_id)"))


def _ensure_evidence_columns() -> None:
    """Non-destructively upgrade pre-existing Extension 04 tables (`attachments`, `evidence_submissions`, `evidence_review_history`)."""
    att_cols = [
        ("idempotency_key", "VARCHAR(128)"),
        ("draft_id", "VARCHAR(64)"),
        ("grievance_id", "VARCHAR(64)"),
        ("task_id", "VARCHAR(64)"),
        ("uploader_user_id", "INTEGER NOT NULL DEFAULT 1"),
        ("uploader_role", "VARCHAR(32) NOT NULL DEFAULT 'CITIZEN'"),
        ("purpose", "VARCHAR(16) NOT NULL DEFAULT 'ISSUE'"),
        ("object_key", "VARCHAR(255) NOT NULL DEFAULT ''"),
        ("preview_object_key", "VARCHAR(255)"),
        ("validated_mime", "VARCHAR(32) NOT NULL DEFAULT 'image/jpeg'"),
        ("width", "INTEGER NOT NULL DEFAULT 0"),
        ("height", "INTEGER NOT NULL DEFAULT 0"),
        ("byte_size", "INTEGER NOT NULL DEFAULT 0"),
        ("sha256", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("scan_status", "VARCHAR(24) NOT NULL DEFAULT 'QUARANTINED'"),
        ("scan_reason", "VARCHAR(255)"),
        ("uploaded_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("captured_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("restricted_lat", "FLOAT"),
        ("restricted_lon", "FLOAT"),
        ("restricted_accuracy_m", "FLOAT"),
        ("location_reference", "VARCHAR(120)"),
        ("landmark_confirmed", "BOOLEAN NOT NULL DEFAULT FALSE" if not IS_SQLITE else "BOOLEAN NOT NULL DEFAULT 0"),
        ("repair_cycle", "INTEGER NOT NULL DEFAULT 1"),
        ("retention_state", "VARCHAR(24) NOT NULL DEFAULT 'ACTIVE'"),
    ]
    ev_cols = [
        ("task_id", "VARCHAR(64)"),
        ("submitted_by_user_id", "INTEGER NOT NULL DEFAULT 1"),
        ("repair_cycle", "INTEGER NOT NULL DEFAULT 1"),
        ("evidence_mode", "VARCHAR(24) NOT NULL DEFAULT 'before_after'"),
        ("baseline_attachment_id", "VARCHAR(64)"),
        ("after_attachment_id", "VARCHAR(64)"),
        ("work_note", "TEXT NOT NULL DEFAULT ''"),
        ("landmark_confirmed", "BOOLEAN NOT NULL DEFAULT FALSE" if not IS_SQLITE else "BOOLEAN NOT NULL DEFAULT 0"),
        ("uncertainty_flags", "JSON" if not IS_SQLITE else "TEXT"),
        ("review_decision", "VARCHAR(24) NOT NULL DEFAULT 'PENDING'"),
        ("reviewer_user_id", "INTEGER"),
        ("review_reason", "TEXT"),
        ("reviewed_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
        ("ai_assessment_status", "VARCHAR(24) NOT NULL DEFAULT 'NOT_RUN'"),
        ("ai_evidence_ids", "JSON" if not IS_SQLITE else "TEXT"),
        ("ai_uncertainty", "TEXT"),
        ("ai_model_version", "VARCHAR(64)"),
        ("ai_findings", "JSON" if not IS_SQLITE else "TEXT"),
        ("created_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
    ]
    hist_cols = [
        ("evidence_id", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("grievance_id", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("reviewer_user_id", "INTEGER NOT NULL DEFAULT 1"),
        ("decision", "VARCHAR(24) NOT NULL DEFAULT 'PENDING'"),
        ("reason", "TEXT NOT NULL DEFAULT ''"),
        ("created_at", "TIMESTAMP" if not IS_SQLITE else "DATETIME"),
    ]
    with engine.begin() as conn:
        # 1. Upgrade attachments columns
        if IS_SQLITE:
            existing_att = {row[1] for row in conn.execute(text("PRAGMA table_info(attachments)")).fetchall()}
            for col_name, col_type in att_cols:
                if col_name not in existing_att:
                    conn.execute(text(f"ALTER TABLE attachments ADD COLUMN {col_name} {col_type}"))
        else:
            for col_name, col_type in att_cols:
                conn.execute(text(f"ALTER TABLE attachments ADD COLUMN IF NOT EXISTS {col_name} {col_type}"))

        # 2. Detect & non-destructively upgrade legacy pre-unification evidence_submissions (old PK `id`, missing `evidence_id`)
        if IS_SQLITE:
            existing_ev = {row[1] for row in conn.execute(text("PRAGMA table_info(evidence_submissions)")).fetchall()}
        else:
            existing_ev = {
                row[0]
                for row in conn.execute(
                    text("SELECT column_name FROM information_schema.columns WHERE table_name = 'evidence_submissions'")
                ).fetchall()
            }

        if existing_ev and "evidence_id" not in existing_ev:
            legacy_count = conn.execute(text("SELECT COUNT(*) FROM evidence_submissions")).scalar() or 0
            if legacy_count > 0:
                legacy_backup = f"evidence_submissions_legacy_{int(datetime.now(timezone.utc).timestamp())}"
                conn.execute(text(f"ALTER TABLE evidence_submissions RENAME TO {legacy_backup}"))
                EvidenceSubmission.__table__.create(bind=conn)
                false_lit = "0" if IS_SQLITE else "FALSE"
                json_empty = "'[]'" if IS_SQLITE else "'[]'::json"
                conn.execute(
                    text(
                        f"""
                        INSERT INTO evidence_submissions (
                            evidence_id, grievance_id, submitted_by_user_id, repair_cycle, evidence_mode,
                            work_note, landmark_confirmed, uncertainty_flags, review_decision,
                            reviewer_user_id, review_reason, reviewed_at,
                            ai_assessment_status, ai_evidence_ids, ai_uncertainty, ai_findings, created_at
                        )
                        SELECT
                            'EVD-LEGACY-' || CAST(id AS VARCHAR),
                            grievance_id,
                            COALESCE(after_submitted_by, before_submitted_by, 1),
                            1,
                            COALESCE(evidence_mode, 'legacy'),
                            COALESCE(after_note_text, before_note_text, ''),
                            {false_lit},
                            {json_empty},
                            COALESCE(review_decision, 'PENDING'),
                            human_reviewer_id,
                            review_notes,
                            reviewed_at,
                            CASE WHEN ai_source LIKE 'gemini:%' THEN 'COMPLETED' ELSE 'NOT_RUN' END,
                            {json_empty},
                            ai_explanation,
                            {json_empty},
                            COALESCE(created_at, CURRENT_TIMESTAMP)
                        FROM {legacy_backup}
                        """
                    )
                )
            else:
                conn.execute(text("DROP TABLE evidence_submissions"))
                EvidenceSubmission.__table__.create(bind=conn)
        else:
            if IS_SQLITE:
                for col_name, col_type in ev_cols:
                    if col_name not in existing_ev:
                        conn.execute(text(f"ALTER TABLE evidence_submissions ADD COLUMN {col_name} {col_type}"))
            else:
                for col_name, col_type in ev_cols:
                    conn.execute(text(f"ALTER TABLE evidence_submissions ADD COLUMN IF NOT EXISTS {col_name} {col_type}"))

        # 3. Upgrade evidence_review_history columns
        if IS_SQLITE:
            existing_rh = {row[1] for row in conn.execute(text("PRAGMA table_info(evidence_review_history)")).fetchall()}
            for col_name, col_type in hist_cols:
                if col_name not in existing_rh:
                    conn.execute(text(f"ALTER TABLE evidence_review_history ADD COLUMN {col_name} {col_type}"))
        else:
            for col_name, col_type in hist_cols:
                conn.execute(text(f"ALTER TABLE evidence_review_history ADD COLUMN IF NOT EXISTS {col_name} {col_type}"))

        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_attachments_grievance_id ON attachments (grievance_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_attachments_draft_id ON attachments (draft_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_evidence_submissions_grievance_id ON evidence_submissions (grievance_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_evidence_submissions_review_decision ON evidence_submissions (review_decision)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_evidence_review_history_evidence_id ON evidence_review_history (evidence_id)"))


def _run_schema_and_seed() -> None:
    if IS_SQLITE:
        with engine.begin() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
            conn.execute(text("PRAGMA busy_timeout=30000"))
    Base.metadata.create_all(bind=engine)
    _ensure_user_columns()
    _ensure_department_columns()
    _ensure_grievance_columns()
    _ensure_draft_columns()
    _ensure_task_columns()
    _ensure_evidence_columns()
    ensure_global_supervisor_unique_index()
    data_dir = resolve_data_dir()
    db = SessionLocal()
    try:
        c = _seed_categories(db, data_dir)
        d = _seed_departments(db, data_dir)
        u = _seed_users(db, data_dir)
        r = _seed_rag_cases(db, data_dir)
        if any((c, d, u, r)):
            logger.info(
                "Seeded database from %s: categories=%d, departments=%d, users=%d, rag_cases=%d",
                data_dir, c, d, u, r,
            )
    finally:
        db.close()


def init_db_and_load_csvs() -> None:
    """Create tables and run one-time CSV seeding safely across workers."""
    if not IS_SQLITE:
        # Acquire PostgreSQL advisory lock so concurrent workers don't race on create_all/seed.
        with engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": ADVISORY_LOCK_ID})
            conn.commit()
            try:
                _run_schema_and_seed()
            finally:
                try:
                    conn.execute(
                        text("SELECT pg_advisory_unlock(:lock_id)"),
                        {"lock_id": ADVISORY_LOCK_ID},
                    )
                    conn.commit()
                except Exception as exc:
                    logger.warning("Failed to release advisory lock: %s", exc)
    else:
        _run_schema_and_seed()
