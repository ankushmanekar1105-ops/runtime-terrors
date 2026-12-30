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
    create_engine,
    text,
)
from sqlalchemy.orm import Session, declarative_base, sessionmaker

logger = logging.getLogger(__name__)

# Load repo-root .env without overriding explicit process environment variables
# (so `python run.py sqlite` can override DATABASE_URL cleanly).
BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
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
IS_SQLITE = DATABASE_URL.startswith("sqlite:")

_engine_kwargs: dict = {"future": True}
if IS_SQLITE:
    _engine_kwargs["connect_args"] = {"check_same_thread": False}
else:
    _engine_kwargs.update(
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=5,
        max_overflow=10,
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
    """Stores Citizen & Officer accounts. Replaces runtime users_auth.csv."""

    __tablename__ = "users"
    id = Column(Integer, primary_key=True, autoincrement=True)
    role = Column(String(20), nullable=False, index=True)  # CITIZEN | OFFICER
    mobile_number = Column(String(20), unique=True, nullable=True, index=True)
    email = Column(String(255), unique=True, nullable=True, index=True)
    name = Column(String(255), nullable=False)
    taluka = Column(String(100), nullable=False, default="Nanded")
    salt = Column(String(64), nullable=False)            # Explicit 128-bit per-user random hex salt
    password_hash = Column(String(255), nullable=False)  # Salted + peppered bcrypt hash
    is_active = Column(Boolean, nullable=False, default=True)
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
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow)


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


class EvidenceSubmission(Base):
    """Extension 04: Citizen before-photo + Officer after-photo & anti-spoofing audit record."""

    __tablename__ = "evidence_submissions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    grievance_id = Column(String, nullable=False, index=True)
    evidence_mode = Column(String(20), nullable=False, default="before_after")  # before_after | officer_note

    # Citizen BEFORE photo ownership & metadata
    before_submitted_by = Column(Integer, nullable=True, index=True)
    before_photo_path = Column(String(512), nullable=True)
    before_mime_type = Column(String(64), nullable=True)
    before_sha256 = Column(String(64), nullable=True, index=True)
    before_phash = Column(String(64), nullable=True)
    before_dhash = Column(String(64), nullable=True)
    before_crop_hashes = Column(JSON, default=list)
    before_width = Column(Integer, nullable=True)
    before_height = Column(Integer, nullable=True)
    before_blur_score = Column(Float, nullable=True)
    before_exif_json = Column(JSON, default=dict)
    before_note_text = Column(Text, default="")
    before_uploaded_at = Column(DateTime(timezone=True), nullable=True)

    # Officer AFTER photo ownership & metadata
    after_submitted_by = Column(Integer, nullable=True, index=True)
    after_photo_path = Column(String(512), nullable=True)
    after_mime_type = Column(String(64), nullable=True)
    after_sha256 = Column(String(64), nullable=True, index=True)
    after_phash = Column(String(64), nullable=True)
    after_dhash = Column(String(64), nullable=True)
    after_crop_hashes = Column(JSON, default=list)
    after_width = Column(Integer, nullable=True)
    after_height = Column(Integer, nullable=True)
    after_blur_score = Column(Float, nullable=True)
    after_exif_json = Column(JSON, default=dict)
    after_note_text = Column(Text, default="")
    after_uploaded_at = Column(DateTime(timezone=True), nullable=True)

    # Multimodal AI + deterministic verification findings
    ai_verdict = Column(String(32), nullable=False, default="NEEDS_MORE_EVIDENCE")  # PLAUSIBLE | NEEDS_MORE_EVIDENCE | SUSPICIOUS
    ai_source = Column(String(32), nullable=False, default="deterministic_only")   # gemini | deterministic_only
    ai_explanation = Column(Text, default="")
    ai_disclaimer = Column(
        Text,
        default="An AI assessment alone cannot prove that a repair happened. Human verification is required for doubtful, suspicious, or uncertain evidence.",
    )
    matched_findings = Column(JSON, default=list)
    suspicious_findings = Column(JSON, default=list)
    uncertain_findings = Column(JSON, default=list)

    # Human-in-the-loop review state
    needs_human_review = Column(Boolean, nullable=False, default=True)
    human_reviewer_id = Column(Integer, nullable=True, index=True)
    review_decision = Column(String(32), nullable=False, default="PENDING")  # PENDING | APPROVED | REJECTED | REQUEST_MORE_EVIDENCE
    review_notes = Column(Text, default="")
    reviewed_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow)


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


def _run_schema_and_seed() -> None:
    Base.metadata.create_all(bind=engine)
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
