"""
FastAPI Application & REST API for Runtime Terrors (HackFusion 4.0).

Implements the full baseline contract in docs/api.contract.md and backend/app blueprints:
- Lifespan startup/shutdown (DB init + advisory-locked CSV seeding, TF-IDF RAG indexing, Langfuse)
- Salted+peppered bcrypt auth with stateless PyJWT + HTTPBearer for Swagger /docs
- Citizen & Officer RBAC flows, audio intake, dispute reopening, RAG resolution feedback loop
- Signed async outbound webhooks via BackgroundTasks
"""
from __future__ import annotations

import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, Response as RawResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, or_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents import (
    find_duplicate_cluster,
    is_c030_sensitive,
    local_advisor,
    log_ai_action,
    mask_pii,
    run_action_dispatcher,
    run_intake_agent,
    run_policy_and_predictive_gate,
    run_rag_agent,
)
from app.connectivity_service import (
    advance_sla_escalation_ladder,
    compute_citizen_display_status,
    create_notification,
    get_connectivity_config,
    record_escalation,
    run_reminder_and_escalation_sweep,
    send_single_reminder,
)
from app.database import (
    AccountAuditEvent,
    AssignmentHistory,
    Attachment,
    AuditLog,
    CategoryMaster,
    CitizenDraft,
    CitizenVerificationToken,
    DepartmentDirectory,
    DepartmentTask,
    EscalationEvent,
    EvidenceReviewHistory,
    EvidenceSubmission,
    FollowUpMessage,
    GrievanceOverrideHistory,
    GrievanceTicket,
    HotspotCluster,
    IS_SQLITE,
    InAppNotification,
    ManagerAssignment,
    PasswordResetToken,
    PolicyImpactLog,
    PolicyRejectionLog,
    PolicySnapshot,
    RagCase,
    RateLimitBucket,
    ReminderLog,
    SecurityEvent,
    SessionLocal,
    StaffInvitation,
    StaffInvitationInbox,
    TaskDependency,
    TaskEscalation,
    TaskStatusHistory,
    TaskTransferHistory,
    User,
    WebhookLog,
    engine,
    ensure_global_supervisor_unique_index,
    format_iso,
    get_db,
    init_db_and_load_csvs,
    utcnow,
)
from app.gemini_chat import (
    ChatError,
    MAX_REQUEST_BYTES,
    generate_chat_reply,
    rate_limiter,
)
from app.hotspot_service import (
    AI_DISCLAIMER as HOTSPOT_DISCLAIMER,
    get_hotspot_config,
    run_demo_hotspots,
    run_production_hotspot_analysis,
)
from app.task_service import (
    _record_status_change,
    add_dependency,
    auto_create_multi_dept_tasks,
    compute_grievance_task_progress,
    confirm_task_readiness,
    detect_multi_departments,
    get_incomplete_mandatory_tasks,
    get_incomplete_prerequisites,
    get_loop_threshold,
    is_task_verified_complete,
    reopen_department_task,
    resolve_department,
    resolve_loop_escalation,
    seed_grv_2026_0006_demo,
    serialize_citizen_task,
    serialize_task,
    setup_demo_ext03,
    transfer_task,
    unlock_dependent_tasks,
    validate_ai_task_plan,
    verify_department_task,
)
from app.evidence_verifier import AI_DISCLAIMER, verify_attachment_pair
from app.routing_service import (
    assign_ticket_on_submit,
    departments_match,
    escalate_max_evidence_attempts,
    flag_ticket_conflict,
    get_blocked_duty_officer_ids,
    get_department_info,
    is_department_active,
    list_active_department_duty_officers,
    pick_global_supervisor,
    pick_least_loaded_duty_officer,
    record_assignment_history,
    report_incorrect_assignment,
    supervisor_assign_ticket,
)
from app.manage import sync_hf_principal_if_present
from app.media_service import (
    MAX_IMAGE_BYTES,
    MAX_ISSUE_IMAGES_PER_CASE,
    MediaValidationError,
    delete_private_object,
    read_private_object,
    scan_and_sanitize_attachment,
    store_private_object,
    strip_image_metadata,
    validate_and_inspect_image,
    validate_upload_extension,
)
from app.storage import StorageError, log_storage_backend_status, presign_get_url
from app.translation_service import translate_complaint_to_english
from app.security_guard import (
    detect_adversarial_intent,
    record_security_event,
    run_ext02_demo_check,
    strip_adversarial_clauses,
)
from app.rag_store import index_historical_grievances, persist_and_index_rag_case
from app.schemas import (
    AcceptInvitationRequest,
    AttachmentAcceptedResponse,
    AttachmentMetadataResponse,
    AudioDraftResponse,
    AuthResponse,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    ResetPasswordRequest,
    CategoryItem,
    ChatRequest,
    ChatResponse,
    CitizenAnswersRequest,
    CitizenReplyRequest,
    CitizenTicketItem,
    CitizenTicketListResponse,
    CitizenVerifyRequest,
    DisputeRequest,
    DraftCreateRequest,
    DraftItemResponse,
    DraftResponse,
    DraftSaveRequest,
    EscalateRequest,
    EvidenceLinkRequest,
    EvidenceResponse,
    EvidenceReviewRequest,
    FollowUpRequest,
    GrievanceDraftRequest,
    GrievanceDraftResponse,
    GrievanceSubmitRequest,
    GrievanceSubmitResponse,
    HealthResponse,
    HotspotAnalyzeRequest,
    HotspotDemoRequest,
    HotspotReviewRequest,
    InvitationRevokeRequest,
    LoginRequest,
    SeniorOfficerInviteRequest,
    SeniorOfficerInviteResponse,
    OfficerTicketItem,
    OfficerTicketListResponse,
    OfficerTicketUpdateRequest,
    OfficerTicketUpdateResponse,
    LivePolicyPatchRequest,
    AdminCreateUserRequest,
    AssignmentHistoryItem,
    DepartmentStatusRequest,
    GlobalSupervisorMigrateRequest,
    GlobalSupervisorReplaceRequest,
    IncorrectAssignmentRequest,
    PolicyDemoResetRequest,
    RemindRequest,
    ResolveLoopRequest,
    SignupAcceptedResponse,
    SignupRequest,
    SimilarCaseSchema,
    StaffDisableRequest,
    StaffInvitationRequest,
    StaffInvitationResponse,
    SupervisorAssignRequest,
    SupervisorAssignResponse,
    SupervisorDutyOfficerItem,
    SupervisorDutyOfficerListResponse,
    SweepRequest,
    TaskAssignRequest,
    TaskCompleteRequest,
    TaskCreateRequest,
    TaskDemoRequest,
    TaskDependencyRequest,
    TaskReadinessRequest,
    TaskReopenRequest,
    TaskTransferRequest,
    TaskUpdateRequest,
    TaskVerifyRequest,
    WebhookLogItem,
)
from app.security import (
    create_access_token,
    decrypt_mfa_secret,
    decode_access_token,
    digest_token,
    encrypt_mfa_secret,
    generate_opaque_token,
    generate_salt,
    hash_secret,
    verify_secret,
    verify_totp,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

# Optional Langfuse client (graceful no-op if keys missing or init fails)
_langfuse_client = None


def _init_langfuse():
    global _langfuse_client
    pk = os.getenv("LANGFUSE_PUBLIC_KEY", "").strip()
    sk = os.getenv("LANGFUSE_SECRET_KEY", "").strip()
    if not pk or not sk or pk.startswith("your_"):
        return None
    try:
        from langfuse import get_client  # type: ignore

        _langfuse_client = get_client()
        logger.info("Langfuse client initialized.")
    except Exception as exc:
        logger.warning("Langfuse init skipped: %s", type(exc).__name__)
        _langfuse_client = None
    return _langfuse_client


async def _reminder_scheduler_loop(interval_seconds: int):
    import asyncio
    from starlette.concurrency import run_in_threadpool

    while True:
        await asyncio.sleep(interval_seconds)
        try:
            def _run_once():
                db = SessionLocal()
                try:
                    return run_reminder_and_escalation_sweep(db)
                finally:
                    db.close()

            res = await run_in_threadpool(_run_once)
            if res.get("reminders_sent_count") or res.get("escalated_count"):
                logger.info(
                    "Reminder scheduler sweep: reminders=%s escalated=%s",
                    res.get("reminders_sent_count"),
                    res.get("escalated_count"),
                )
        except Exception as exc:
            logger.warning("Reminder scheduler sweep failed: %s", type(exc).__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    import asyncio

    logger.info("Starting Runtime Terrors Grievance Redressal API...")
    init_db_and_load_csvs()
    index_historical_grievances()
    _init_langfuse()
    log_storage_backend_status()

    scheduler_task = None
    sched_enabled = os.getenv("ENABLE_REMINDER_SCHEDULER", "true").strip().lower() in ("1", "true", "yes")
    if sched_enabled and not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            interval_sec = max(60, int(os.getenv("REMINDER_SWEEP_INTERVAL_SECONDS", "1800").strip()))
        except ValueError:
            interval_sec = 1800
        scheduler_task = asyncio.create_task(_reminder_scheduler_loop(interval_sec))
        logger.info("Reminder scheduler started (interval=%ss).", interval_sec)

    yield

    if scheduler_task is not None:
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass
    if _langfuse_client is not None:
        try:
            _langfuse_client.flush()
            if hasattr(_langfuse_client, "shutdown"):
                _langfuse_client.shutdown()
        except Exception as exc:
            logger.warning("Langfuse shutdown warning: %s", type(exc).__name__)


app = FastAPI(
    title="HackFusion 4 Agentic Grievance Redressal API",
    description="Multilingual citizen grievance intake, RAG precedent retrieval, safety policy gate, and officer redressal portal.",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS middleware (explicit methods & headers; origins controlled via CORS_ORIGINS)
_raw_origins = os.getenv("CORS_ORIGINS", "*").strip()
_cors_origins = ["*"] if _raw_origins == "*" else [o.strip() for o in _raw_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=(_cors_origins != ["*"]),
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
    expose_headers=["X-Request-ID"],
)

_MAX_REQUEST_BYTES = max(1_048_576, int(os.getenv("MAX_REQUEST_BYTES", str(15 * 1024 * 1024))))

# Phase 16: Bounded concurrency semaphores & lightweight in-process performance counters
import threading as _threading

_METRICS_LOCK = _threading.Lock()
_PERF_METRICS: Dict[str, Any] = {
    "active_requests": 0,
    "total_requests": 0,
    "status_4xx": 0,
    "status_429": 0,
    "status_5xx": 0,
    "status_503": 0,
    "total_latency_ms": 0.0,
    "max_latency_ms": 0.0,
}

# Bound concurrent expensive bcrypt & Gemini calls so spikes degrade gracefully (503) instead of OOM/freeze
_LOGIN_SEMAPHORE = _threading.BoundedSemaphore(max(2, int(os.getenv("MAX_CONCURRENT_LOGINS", "8"))))
_TRANSLATE_SEMAPHORE = _threading.BoundedSemaphore(max(2, int(os.getenv("MAX_CONCURRENT_TRANSLATES", "6"))))

# Thread-safe TTL cache for public /api/stats (zero private/user data cached)
_STATS_CACHE_LOCK = _threading.Lock()
_STATS_CACHE_TTL_SEC = max(0, int(os.getenv("STATS_CACHE_TTL_SECONDS", "15")))
_STATS_CACHE: Dict[str, Any] = {"expires_at": 0.0, "payload": None}


def _apply_security_headers(response: Response, request: Request, request_id: str) -> Response:
    response.headers.setdefault("X-Request-ID", request_id)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
    # Enable HSTS only on HTTPS requests (never breaks local HTTP development)
    fwd_proto = request.headers.get("x-forwarded-proto", "").lower()
    if request.url.scheme == "https" or fwd_proto == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    from fastapi.responses import JSONResponse

    request_id = (request.headers.get("x-request-id") or "").strip()[:64] or uuid.uuid4().hex
    request.state.request_id = request_id

    # Guard against oversized payloads (allows up to 15 MB by default for images/audio)
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > _MAX_REQUEST_BYTES:
                resp = JSONResponse(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    content={"detail": "Request payload is too large.", "request_id": request_id},
                )
                return _apply_security_headers(resp, request, request_id)
        except ValueError:
            pass

    # Attach lightweight request identity context for observability if Bearer JWT is valid
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1].strip()
        try:
            request.state.user_claims = decode_access_token(token)
        except ValueError:
            request.state.user_claims = None
    else:
        request.state.user_claims = None

    started = time.perf_counter()
    with _METRICS_LOCK:
        _PERF_METRICS["active_requests"] += 1
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("Unhandled exception [request_id=%s] %s %s", request_id, request.method, request.url.path)
        response = JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An internal server error occurred.", "request_id": request_id},
        )
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        with _METRICS_LOCK:
            _PERF_METRICS["active_requests"] = max(0, _PERF_METRICS["active_requests"] - 1)
            _PERF_METRICS["total_requests"] += 1
            _PERF_METRICS["total_latency_ms"] += elapsed_ms
            if elapsed_ms > _PERF_METRICS["max_latency_ms"]:
                _PERF_METRICS["max_latency_ms"] = elapsed_ms
    sc = response.status_code
    if 400 <= sc < 500:
        with _METRICS_LOCK:
            _PERF_METRICS["status_4xx"] += 1
            if sc == 429:
                _PERF_METRICS["status_429"] += 1
    elif sc >= 500:
        with _METRICS_LOCK:
            _PERF_METRICS["status_5xx"] += 1
            if sc == 503:
                _PERF_METRICS["status_503"] += 1
    return _apply_security_headers(response, request, request_id)


bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please provide a Bearer token.",
        )
    try:
        claims = decode_access_token(credentials.credentials)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))

    try:
        user_id = int(claims["sub"])
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token subject.")

    user = db.query(User).filter(User.id == user_id, User.is_active == True, User.is_verified == True).first()  # noqa: E712
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or inactive credentials.")
    token_sv = claims.get("sv")
    if token_sv is not None and int(token_sv) != int(user.session_version or 1):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been revoked.")
    return user


def _effective_role(role: str) -> str:
    return "DUTY_OFFICER" if role == "OFFICER" else role


_STAFF_ROLES = {"DUTY_OFFICER", "SUPERVISOR", "SENIOR_OFFICER"}
_REVIEWER_ROLES = {"SUPERVISOR", "SENIOR_OFFICER"}
_INVITE_TARGET_BY_ROLE = {
    "POLICY_ADMIN": "SENIOR_OFFICER",
    "SENIOR_OFFICER": "SUPERVISOR",
    "SUPERVISOR": "DUTY_OFFICER",
}


def _check_rate_limit(db: Session, bucket_key: str, limit: int) -> None:
    window = int(time.time() // 60)
    row = (
        db.query(RateLimitBucket)
        .filter(RateLimitBucket.bucket_key == bucket_key, RateLimitBucket.window_minute == window)
        .first()
    )
    if row is None:
        db.add(RateLimitBucket(bucket_key=bucket_key, window_minute=window, count=1))
        db.commit()
        return
    row.count = int(row.count) + 1
    db.commit()
    if row.count > limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please retry shortly.",
            headers={"Retry-After": "60"},
        )


def _client_ip(request: Request) -> str:
    return (request.client.host if request.client else "unknown")[:64]


def _record_account_audit(
    db: Session,
    event_type: str,
    *,
    actor_user_id: Optional[int] = None,
    actor_label: str = "SYSTEM",
    target_user_id: Optional[int] = None,
    invitation_id: Optional[str] = None,
    detail: str = "",
) -> None:
    db.add(
        AccountAuditEvent(
            event_type=event_type,
            actor_user_id=actor_user_id,
            actor_label=actor_label,
            target_user_id=target_user_id,
            invitation_id=invitation_id,
            detail=mask_pii(detail)[:500],
        )
    )


def _ticket_in_staff_scope(user: User, ticket: GrievanceTicket, db: Optional[Session] = None) -> bool:
    role = _effective_role(user.role)
    if role in ("SENIOR_OFFICER", "SUPERVISOR"):
        # Global Supervisor & Senior Officer have visibility across all departments and talukas.
        return True
    if role == "DUTY_OFFICER" and ticket.assigned_to_user_id is not None and ticket.assigned_to_user_id == user.id:
        return True
    if role == "DUTY_OFFICER":
        if user.taluka and ticket.taluka and user.taluka.lower() != ticket.taluka.lower():
            return False
        if user.department_id and ticket.department_id and not departments_match(user.department_id, ticket.department_id):
            if db is not None:
                has_linked = (
                    db.query(DepartmentTask.task_id)
                    .filter(
                        DepartmentTask.grievance_id == ticket.grievance_id,
                        DepartmentTask.department_id == user.department_id,
                    )
                    .first()
                    is not None
                )
                if has_linked:
                    return True
            return False
        return True
    return False


def _assert_task_department_access(user: User, task: DepartmentTask, require_assignee: bool = False) -> None:
    """Enforce department task ownership: Senior Officers & Global Supervisor can manage across depts; duty officers own their assigned dept task."""
    eff = _effective_role(user.role)
    if eff in ("SENIOR_OFFICER", "SUPERVISOR"):
        return
    if user.role == "OFFICER" and not user.department_id:
        return
    if user.department_id and not departments_match(user.department_id, task.department_id):
        raise HTTPException(
            status_code=403,
            detail=f"Only officers assigned to {task.department_name} ({task.department_id}) or a Supervisor/Senior Officer can modify this task.",
        )
    if require_assignee and eff == "DUTY_OFFICER" and task.assigned_officer_id is not None and task.assigned_officer_id != user.id:
        raise HTTPException(
            status_code=403,
            detail=f"This task is assigned to another duty officer ({task.assigned_officer_name}).",
        )


def _utc_aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def get_verified_extension_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> int:
    """Verify JWT and confirm active user, releasing the DB connection immediately.

    Prevents holding two simultaneous pool checkouts during extension transactions.
    """
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please provide a Bearer token.",
        )
    try:
        claims = decode_access_token(credentials.credentials)
        user_id = int(claims["sub"])
        token_sv = claims.get("sv")
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))

    db = SessionLocal()
    try:
        row = (
            db.query(User.id, User.session_version)
            .filter(User.id == user_id, User.is_active == True, User.is_verified == True)  # noqa: E712
            .first()
        )
    finally:
        db.close()
    if not row:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or inactive credentials.")
    if token_sv is not None and int(token_sv) != int(row[1] or 1):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been revoked.")
    return int(row[0])


def _legacy_evidence_fail_closed(_case, _evidence) -> bool:
    """Fail-closed until authoritative V1/V2 legacy evidence rules are wired."""
    return False


# Mount Runtime Terrors isolated extension staging API when running on PostgreSQL.
if not IS_SQLITE:
    from app.extensions.integration import install as install_extensions

    install_extensions(
        app,
        engine=engine,
        current_user=get_verified_extension_user,
        user_id=lambda uid: uid,
        sensitive_override=is_c030_sensitive,
        legacy_evidence=_legacy_evidence_fail_closed,
        local_advisor=local_advisor,
    )
    logger.info("Mounted /extensions staging API on synchronous postgresql+psycopg engine.")
else:
    logger.info("Skipping /extensions mount (requires PostgreSQL; currently running on SQLite).")


def require_citizen(user: User = Depends(get_current_user)) -> User:
    if user.role != "CITIZEN":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Citizen access required.")
    return user


def require_officer(user: User = Depends(get_current_user)) -> User:
    if _effective_role(user.role) not in _STAFF_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Officer access required.")
    return user


def require_reviewer(user: User = Depends(get_current_user)) -> User:
    if _effective_role(user.role) not in _REVIEWER_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Supervisor or Senior Officer access required.")
    return user


def require_manager(user: User = Depends(get_current_user)) -> User:
    if _effective_role(user.role) not in _INVITE_TARGET_BY_ROLE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Authorized manager role required.")
    return user


def require_policy_admin(user: User = Depends(get_current_user)) -> User:
    if _effective_role(user.role) != "POLICY_ADMIN":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Policy Admin access required.")
    return user


def require_senior_officer(user: User = Depends(get_current_user)) -> User:
    if _effective_role(user.role) != "SENIOR_OFFICER":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Senior Officer access required.")
    return user


def _known_localities(db: Session, taluka: str) -> List[str]:
    rows = (
        db.query(GrievanceTicket.locality)
        .filter(GrievanceTicket.taluka == taluka, GrievanceTicket.locality.isnot(None))
        .distinct()
        .all()
    )
    return [r[0] for r in rows if r[0] and r[0] != "Unspecified"]


def _generate_grievance_id(db: Session) -> str:
    year = datetime.now(timezone.utc).year
    prefix = f"GRV-{year}-"
    existing = (
        db.query(GrievanceTicket.grievance_id)
        .filter(GrievanceTicket.grievance_id.like(f"{prefix}%"))
        .all()
    )
    max_num = 0
    for (gid,) in existing:
        m = re.match(rf"^{re.escape(prefix)}(\d+)$", gid or "")
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"{prefix}{max_num + 1:04d}"


def _bg_dispatch_webhook(grievance_id: str, department_id: str, event_type: str) -> None:
    """Background task with its own isolated SQLAlchemy session."""
    db = SessionLocal()
    try:
        ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
        if not ticket:
            return
        dept = db.query(DepartmentDirectory).filter(DepartmentDirectory.department_id == department_id).first()
        run_action_dispatcher(db=db, ticket=ticket, dept=dept, event_type=event_type, send_http=True)
    except Exception as exc:
        logger.warning("Background webhook task error for %s: %s", grievance_id, type(exc).__name__)
    finally:
        db.close()


def _redact_contact_for_response(contact: Optional[str]) -> str:
    if not contact:
        return "Not provided"
    if str(contact).startswith("HIDDEN:"):
        return "HIDDEN (Protected Identity)"
    return str(contact)


def _to_citizen_item(t: GrievanceTicket, progress: Optional[Dict[str, Any]] = None) -> CitizenTicketItem:
    pr = progress or {}
    return CitizenTicketItem(
        grievance_id=t.grievance_id,
        summary=t.ai_summary or "",
        masked_text=t.masked_text or "",
        department=t.department or "",
        taluka=t.taluka or "",
        locality=t.locality or "Unspecified",
        priority=t.priority or "MEDIUM",
        status=t.status or "OPEN",
        sla_deadline=format_iso(t.sla_deadline),
        resolution_notes=t.resolution_notes or "",
        created_at=format_iso(t.created_at) or "",
        last_synced_at=format_iso(t.last_synced_at or t.created_at),
        awaiting_citizen_reply=bool(t.awaiting_citizen_reply),
        reminder_count=int(t.reminder_count or 0),
        needs_human_attention=bool(t.needs_human_attention),
        escalation_reason=t.escalation_reason,
        citizen_display_status=compute_citizen_display_status(t),
        policy_version=t.policy_version or "V1",
        missing_fields=list(t.missing_fields_json or []),
        escalation_level=int(t.escalation_level or 0),
        escalation_owner_role=t.escalation_owner_role or "DUTY_OFFICER",
        prior_sla_deadline=format_iso(t.prior_sla_deadline),
        original_complaint_text=mask_pii(t.original_complaint_text) if t.original_complaint_text else None,
        original_language=t.original_language or t.language,
        translated_complaint_text=t.translated_complaint_text,
        translation_status=t.translation_status or "NOT_NEEDED",
        translation_provider=t.translation_provider or "none",
        is_multi_department=bool(pr.get("is_multi_department", False)),
        total_mandatory_tasks=int(pr.get("total_mandatory_tasks", 0)),
        completed_mandatory_tasks=int(pr.get("completed_mandatory_tasks", 0)),
        progress_percent=int(pr.get("progress_percent", 0)),
        eligible_for_closure=bool(pr.get("eligible_for_closure", True)),
    )


def _remaining_hours(deadline: Optional[datetime]) -> Optional[float]:
    if deadline is None:
        return None
    dl = deadline if deadline.tzinfo is not None else deadline.replace(tzinfo=timezone.utc)
    diff = (dl - datetime.now(timezone.utc)).total_seconds() / 3600.0
    return round(diff, 1)


def _to_officer_item(t: GrievanceTicket, ev_count: int = 0, progress: Optional[Dict[str, Any]] = None) -> OfficerTicketItem:
    pr = progress or {}
    return OfficerTicketItem(
        grievance_id=t.grievance_id,
        citizen_name="Protected Citizen" if str(t.citizen_contact or "").startswith("HIDDEN:") else (t.citizen_name or "Anonymous Citizen"),
        citizen_mobile=_redact_contact_for_response(t.citizen_contact),
        summary=t.ai_summary or "",
        masked_text=t.masked_text or "",
        category_id=t.category_id or "",
        department_id=t.department_id or "",
        department=t.department or "",
        assigned_to_user_id=t.assigned_to_user_id,
        assigned_officer=t.assigned_officer,
        assigned_role=t.assigned_role,
        assigned_at=format_iso(t.assigned_at),
        has_conflict=bool(t.has_conflict),
        conflict_reason=t.conflict_reason,
        ai_suggested_department=t.ai_suggested_department,
        ai_suggested_department_id=t.ai_suggested_department_id,
        ai_confidence=t.ai_confidence,
        supervisor_queue_category=t.supervisor_queue_category,
        routing_source=t.routing_source,
        pending_assignment=bool(t.pending_assignment),
        remaining_hours=_remaining_hours(t.sla_deadline),
        evidence_count=int(ev_count or 0),
        evidence_attempt_count=int(t.evidence_attempt_count or 0),
        max_evidence_attempts=int(t.max_evidence_attempts or 5),
        evidence_locked_for_user_id=t.evidence_locked_for_user_id,
        blocked_duty_officer_ids=get_blocked_duty_officer_ids(t),
        taluka=t.taluka or "",
        locality=t.locality or "Unspecified",
        priority=t.priority or "MEDIUM",
        status=t.status or "OPEN",
        duplicate_cluster_id=t.incident_cluster_id,
        suggested_sop=t.suggested_sop or "",
        sla_deadline=format_iso(t.sla_deadline),
        resolution_notes=t.resolution_notes or "",
        created_at=format_iso(t.created_at) or "",
        rag_indexed=bool(t.rag_indexed),
        sla_breach_risk=bool(t.sla_breach_risk),
        awaiting_citizen_reply=bool(t.awaiting_citizen_reply),
        citizen_reply_requested_at=format_iso(t.citizen_reply_requested_at),
        last_citizen_response_at=format_iso(t.last_citizen_response_at),
        last_reminder_at=format_iso(t.last_reminder_at),
        reminder_count=int(t.reminder_count or 0),
        needs_human_attention=bool(t.needs_human_attention),
        escalation_reason=t.escalation_reason,
        last_synced_at=format_iso(t.last_synced_at or t.created_at),
        policy_version=t.policy_version or "V1",
        missing_fields=list(t.missing_fields_json or []),
        escalation_level=int(t.escalation_level or 0),
        escalation_owner_role=t.escalation_owner_role or "DUTY_OFFICER",
        prior_sla_deadline=format_iso(t.prior_sla_deadline),
        original_complaint_text=mask_pii(t.original_complaint_text) if t.original_complaint_text else None,
        original_language=t.original_language or t.language,
        translated_complaint_text=t.translated_complaint_text,
        translation_status=t.translation_status or "NOT_NEEDED",
        translation_provider=t.translation_provider or "none",
        is_multi_department=bool(pr.get("is_multi_department", False)),
        total_mandatory_tasks=int(pr.get("total_mandatory_tasks", 0)),
        completed_mandatory_tasks=int(pr.get("completed_mandatory_tasks", 0)),
        progress_percent=int(pr.get("progress_percent", 0)),
        eligible_for_closure=bool(pr.get("eligible_for_closure", True)),
    )


# --- Health & Public ---

@app.get("/", response_model=HealthResponse, tags=["Health"])
def root():
    return HealthResponse(
        status="online",
        service="HackFusion 4 Agentic Grievance Redressal API",
        docs="/docs",
    )


@app.get("/api/health", tags=["Health"])
def health_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {"status": "healthy", "database": "connected"}
    except Exception as exc:
        logger.error("Health check DB error: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Database unavailable")


@app.get("/api/health/metrics", tags=["Health"])
def health_metrics(user: User = Depends(require_officer)):
    """Protected runtime concurrency & DB pool metrics (no PII or tokens)."""
    del user
    with _METRICS_LOCK:
        snap = dict(_PERF_METRICS)
    total = snap["total_requests"] or 0
    avg_ms = round(snap["total_latency_ms"] / total, 2) if total else 0.0
    pool_info: Dict[str, Any] = {"type": "sqlite" if IS_SQLITE else "postgresql"}
    try:
        pool = engine.pool
        if hasattr(pool, "size"):
            pool_info["pool_size"] = pool.size()
        if hasattr(pool, "checkedin"):
            pool_info["checked_in"] = pool.checkedin()
        if hasattr(pool, "checkedout"):
            pool_info["checked_out"] = pool.checkedout()
        if hasattr(pool, "overflow"):
            pool_info["overflow"] = pool.overflow()
    except Exception:
        pass
    return {
        "active_requests": snap["active_requests"],
        "total_requests": total,
        "avg_latency_ms": avg_ms,
        "max_latency_ms": round(snap["max_latency_ms"], 2),
        "status_4xx": snap["status_4xx"],
        "status_429": snap["status_429"],
        "status_5xx": snap["status_5xx"],
        "status_503": snap["status_503"],
        "db_pool": pool_info,
        "stats_cache_ttl_seconds": _STATS_CACHE_TTL_SEC,
        "translation_cache_entries": len(_TRANSLATION_CACHE),
    }


@app.get("/api/stats", tags=["Health"])
def public_stats(db: Session = Depends(get_db)):
    """Public aggregate counts compatible with frontend/js/app.js (short TTL cached)."""
    now_mono = time.monotonic()
    if _STATS_CACHE_TTL_SEC > 0:
        with _STATS_CACHE_LOCK:
            if _STATS_CACHE["payload"] is not None and now_mono < _STATS_CACHE["expires_at"]:
                return _STATS_CACHE["payload"]
    solved = (
        db.query(func.count(GrievanceTicket.grievance_id))
        .filter(GrievanceTicket.status.in_(["RESOLVED", "AUTO_RESOLVED", "CLOSED"]))
        .scalar()
        or 0
    )
    in_progress = (
        db.query(func.count(GrievanceTicket.grievance_id))
        .filter(GrievanceTicket.status == "IN_PROGRESS")
        .scalar()
        or 0
    )
    waiting = (
        db.query(func.count(GrievanceTicket.grievance_id))
        .filter(GrievanceTicket.status.in_(["OPEN", "HUMAN_REVIEW"]))
        .scalar()
        or 0
    )
    citizens = db.query(func.count(User.id)).filter(User.role == "CITIZEN").scalar() or 0
    sample = db.query(func.count(RagCase.grievance_id)).scalar() or 0
    payload = {
        "solved": solved,
        "in_progress": in_progress,
        "waiting": waiting,
        "citizens": citizens,
        "urban": None,
        "rural": None,
        "unknown": solved + in_progress + waiting,
        "sample": sample,
    }
    if _STATS_CACHE_TTL_SEC > 0:
        with _STATS_CACHE_LOCK:
            _STATS_CACHE["payload"] = payload
            _STATS_CACHE["expires_at"] = now_mono + _STATS_CACHE_TTL_SEC
    return payload


# --- Auth (4 Core Operations for 5 Roles + Staff Lifecycle Management) ---

@app.post("/api/auth/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED, tags=["Auth"])
def signup(req: SignupRequest, request: Request, db: Session = Depends(get_db)):
    ip = _client_ip(request)
    mobile = re.sub(r"\D", "", req.mobile_number)
    _check_rate_limit(db, f"signup:ip:{ip}", 20)
    _check_rate_limit(db, f"signup:id:{mobile}", 5)

    if len(mobile) != 10:
        raise HTTPException(status_code=400, detail="Mobile number must be exactly 10 digits.")
    if not re.fullmatch(r"\d{4}", req.secret.strip()):
        raise HTTPException(status_code=400, detail="PIN must be exactly 4 digits.")

    existing = db.query(User).filter(User.mobile_number == mobile).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this mobile number already exists. Please sign in.",
        )

    salt = generate_salt()
    user = User(
        role="CITIZEN",  # Server-enforced; request schema forbids role/admin/manager/scope.
        mobile_number=mobile,
        email=None,
        name=req.name.strip(),
        district="Nanded",
        department_id=None,
        taluka=(req.taluka or "Nanded").strip(),
        salt=salt,
        password_hash=hash_secret(req.secret.strip(), salt),
        is_active=True,
        is_verified=True,
        mfa_enabled=False,
        session_version=1,
    )
    from sqlalchemy.exc import IntegrityError

    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this mobile number already exists. Please sign in.",
        )

    _record_account_audit(
        db,
        "CITIZEN_SIGNUP",
        target_user_id=user.id,
        detail="Citizen registered directly and issued access token.",
    )
    sync_hf_principal_if_present(db, user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this mobile number already exists. Please sign in.",
        )
    db.refresh(user)

    token = create_access_token(
        user_id=user.id,
        role=user.role,
        identifier=user.mobile_number or mobile,
        name=user.name,
        taluka=user.taluka,
        session_version=int(user.session_version or 1),
        district=user.district or "Nanded",
        department_id=user.department_id,
    )
    return AuthResponse(
        access_token=token,
        token_type="bearer",
        role=user.role,
        identifier=user.mobile_number or mobile,
        name=user.name,
        taluka=user.taluka,
        district=user.district or "Nanded",
        department_id=user.department_id,
    )


@app.post("/api/auth/verify", status_code=status.HTTP_204_NO_CONTENT, tags=["Auth"])
def verify_citizen(req: CitizenVerifyRequest, request: Request, db: Session = Depends(get_db)):
    _check_rate_limit(db, f"verify:ip:{_client_ip(request)}", 20)
    digest = digest_token(req.token)
    tok = db.query(CitizenVerificationToken).filter(CitizenVerificationToken.token_digest == digest).first()
    now = utcnow()
    exp = _utc_aware(tok.expires_at) if tok else None
    now_aware = _utc_aware(now)
    if not tok or tok.used_at is not None or (exp and exp < now_aware):
        raise HTTPException(status_code=400, detail="Invalid or expired verification token.")
    user = db.query(User).filter(User.id == tok.user_id).first()
    if not user:
        raise HTTPException(status_code=400, detail="Invalid or expired verification token.")
    tok.used_at = now
    user.is_verified = True
    _record_account_audit(db, "CITIZEN_VERIFIED", target_user_id=user.id, detail="Citizen verified contact.")
    sync_hf_principal_if_present(db, user)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/api/auth/login", response_model=AuthResponse, tags=["Auth"])
def login(req: LoginRequest, request: Request, db: Session = Depends(get_db)):
    ident = req.identifier.strip()
    _check_rate_limit(db, f"login:ip:{_client_ip(request)}", 40)
    _check_rate_limit(db, f"login:id:{ident.lower()}", 15)

    if "@" in ident:
        email = ident.lower()
        user = db.query(User).filter(func.lower(User.email) == email).first()
        identifier_out = user.email if user and user.email else email
    else:
        mobile = re.sub(r"\D", "", ident)
        user = db.query(User).filter(User.mobile_number == mobile).first()
        identifier_out = user.mobile_number if user and user.mobile_number else mobile

    # Generic 401 on unknown, inactive, unverified, wrong password, or bad MFA.
    generic_err = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials.")
    if not user or not user.is_active or not user.is_verified:
        raise generic_err
    # Bound concurrent CPU-intensive bcrypt verifications so login spikes degrade gracefully
    acquired = _LOGIN_SEMAPHORE.acquire(timeout=3.0)
    if not acquired:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is temporarily busy. Please retry shortly.",
            headers={"Retry-After": "2"},
        )
    try:
        secret_ok = verify_secret(req.secret.strip(), user.salt, user.password_hash)
    finally:
        _LOGIN_SEMAPHORE.release()
    if not secret_ok:
        raise generic_err
    if user.mfa_enabled and _effective_role(user.role) != "DUTY_OFFICER":
        if not req.totp_code or not verify_totp(user.mfa_secret or "", req.totp_code):
            raise generic_err

    # If client passed an optional role selector, confirm server authorization (never trust client role).
    eff_role = _effective_role(user.role)
    if req.role is not None:
        requested = _effective_role(req.role)
        if requested != eff_role:
            raise generic_err

    token = create_access_token(
        user_id=user.id,
        role=user.role,
        identifier=identifier_out,
        name=user.name,
        taluka=user.taluka,
        session_version=int(user.session_version or 1),
        district=user.district or "Nanded",
        department_id=user.department_id,
    )
    return AuthResponse(
        access_token=token,
        token_type="bearer",
        role=user.role,
        identifier=identifier_out,
        name=user.name,
        taluka=user.taluka,
        district=user.district or "Nanded",
        department_id=user.department_id,
    )


@app.post(
    "/api/auth/invitations",
    response_model=StaffInvitationResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Auth"],
)
def create_staff_invitation(
    req: StaffInvitationRequest,
    request: Request,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    manager: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    _check_rate_limit(db, f"invite:ip:{_client_ip(request)}", 20)
    _check_rate_limit(db, f"invite:actor:{manager.id}", 15)

    idem = (idempotency_key or "").strip()
    try:
        uuid.UUID(idem)
    except ValueError:
        raise HTTPException(status_code=422, detail="Idempotency-Key must be a valid UUID.")

    existing_idem = db.query(StaffInvitation).filter(StaffInvitation.idempotency_key == idem).first()
    if existing_idem:
        if existing_idem.inviter_user_id != manager.id:
            raise HTTPException(status_code=409, detail="Idempotency key conflict.")
        return StaffInvitationResponse(
            invitation_id=existing_idem.invitation_id,
            target_role=existing_idem.target_role,
            district=existing_idem.district,
            department_id=existing_idem.department_id,
            taluka=existing_idem.taluka,
            status=existing_idem.status,
            expires_at=format_iso(existing_idem.expires_at) or "",
        )

    manager_role = _effective_role(manager.role)
    target_role = _INVITE_TARGET_BY_ROLE[manager_role]
    contact_norm = req.contact.strip().lower()
    if "@" not in contact_norm:
        raise HTTPException(status_code=422, detail="Staff contact must be a valid email address.")
    if manager.email and manager.email.lower() == contact_norm:
        raise HTTPException(status_code=409, detail="Self-invitation is not permitted.")

    # Scope enforcement derived strictly from inviter authority.
    inv_district = manager.district or "Nanded"
    if req.district and req.district.strip().lower() != inv_district.lower():
        raise HTTPException(status_code=403, detail="Cross-district invitation denied.")

    dept_id = (req.department_id or "").strip() or None
    taluka = (req.taluka or "").strip() or None
    if target_role == "SENIOR_OFFICER":
        dept_id = None
        taluka = inv_district
    elif target_role == "SUPERVISOR":
        # Global Supervisor: department NOT required and explicitly cleared; only 1 active allowed.
        dept_id = None
        taluka = inv_district
        existing_sup = pick_global_supervisor(db)
        if existing_sup is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"An active Global Supervisor already exists ({existing_sup.email or existing_sup.name}). "
                    "Use Admin → Replace Global Supervisor to transfer responsibility safely."
                ),
            )
    elif target_role == "DUTY_OFFICER":
        if not dept_id:
            raise HTTPException(status_code=422, detail="DUTY_OFFICER invitation requires a valid department_id.")
        d_exists, d_active, _ = get_department_info(db, dept_id)
        if not d_exists:
            raise HTTPException(status_code=422, detail=f"Invalid department_id: {dept_id}")
        if not d_active:
            raise HTTPException(status_code=422, detail=f"Department {dept_id} is currently inactive.")
        taluka = taluka or inv_district

    # Reject pre-existing account silently being promoted/overwritten.
    existing_user = db.query(User).filter(func.lower(User.email) == contact_norm).first()
    if existing_user:
        _record_account_audit(
            db,
            "INVITE_CONFLICT_EXISTING_ACCOUNT",
            actor_user_id=manager.id,
            target_user_id=existing_user.id,
            detail="Invitation blocked because contact already exists; identity review required.",
        )
        db.commit()
        raise HTTPException(status_code=409, detail="Contact already exists and requires identity review.")

    # At most one pending invitation per identity and scope.
    pending_dup = (
        db.query(StaffInvitation)
        .filter(
            StaffInvitation.contact_normalized == contact_norm,
            StaffInvitation.target_role == target_role,
            StaffInvitation.district == inv_district,
            StaffInvitation.department_id == dept_id,
            StaffInvitation.taluka == taluka,
            StaffInvitation.status == "PENDING",
        )
        .first()
    )
    if pending_dup:
        raise HTTPException(status_code=409, detail="A pending invitation already exists for this identity and scope.")

    inv_id = f"INV-{uuid.uuid4().hex[:16]}"
    raw_tok, tok_digest = generate_opaque_token()
    expires_at = utcnow() + timedelta(hours=24)

    inv = StaffInvitation(
        invitation_id=inv_id,
        idempotency_key=idem,
        contact_normalized=contact_norm,
        inviter_user_id=manager.id,
        target_role=target_role,
        district=inv_district,
        department_id=dept_id,
        taluka=taluka,
        token_digest=tok_digest,
        status="PENDING",
        expires_at=expires_at,
    )
    db.add(inv)
    db.add(
        StaffInvitationInbox(
            recipient_contact=contact_norm,
            purpose="STAFF_INVITE",
            reference_id=inv_id,
            token_once=raw_tok,
        )
    )
    _record_account_audit(
        db,
        "STAFF_INVITATION_CREATED",
        actor_user_id=manager.id,
        actor_label=manager_role,
        invitation_id=inv_id,
        detail=f"Invited {target_role} for district={inv_district}, dept={dept_id}, taluka={taluka}.",
    )
    db.commit()
    from urllib.parse import quote

    role_label = target_role.replace("_", " ").title()
    base_url = _resolve_frontend_base(req.frontend_origin, request)
    role_qs = f"&role={quote(target_role, safe='')}"
    activation_url = f"{base_url}/#accept-invite?token={quote(raw_tok, safe='')}{role_qs}"
    expires_str = format_iso(expires_at) or ""
    scope_bits = [f"District: {inv_district}"]
    if dept_id:
        scope_bits.append(f"Department: {dept_id}")
    if taluka:
        scope_bits.append(f"Taluka: {taluka}")
    subject = f"Sukrut Grievance Portal — {role_label} Invite ({inv_district})"
    setup_line = (
        "On the activation page, enter your name and create your password (min 10 characters). No MFA code is required.\n"
        if target_role == "DUTY_OFFICER"
        else "On the activation page, set your password (min 10 characters) and link your 6-digit authenticator app (MFA).\n"
    )
    message_text = (
        f"Hello,\n\n"
        f"You have been invited as a {role_label} on the Sukrut Grievance Redressal Portal.\n"
        f"{', '.join(scope_bits)}\n"
        f"Official Email (Login ID): {contact_norm}\n\n"
        f"Tap to activate your account (valid for 24 hours):\n{activation_url}\n\n"
        f"{setup_line}"
        f"Invite ID: {inv_id}"
    )
    whatsapp_url = f"https://wa.me/?text={quote(message_text, safe='')}"
    mailto_url = f"mailto:{quote(contact_norm, safe='@.')}?subject={quote(subject, safe='')}&body={quote(message_text, safe='')}"
    email_sent, email_note = _try_send_smtp_email(contact_norm, subject, message_text)
    return StaffInvitationResponse(
        invitation_id=inv_id,
        target_role=target_role,
        district=inv_district,
        department_id=dept_id,
        taluka=taluka,
        status="PENDING",
        expires_at=expires_str,
        activation_url=activation_url,
        whatsapp_url=whatsapp_url,
        mailto_url=mailto_url,
        message_text=message_text,
        email_sent=email_sent,
        email_note=email_note,
    )


@app.get("/api/auth/invitations/info", tags=["Auth"])
def get_invitation_info(
    token: str = Query(..., min_length=16, max_length=256),
    db: Session = Depends(get_db),
):
    """Return minimal role/MFA requirement for a pending invitation token (no PII exposed)."""
    tok_digest = digest_token(token.strip())
    inv = db.query(StaffInvitation).filter(StaffInvitation.token_digest == tok_digest).first()
    if not inv or inv.status != "PENDING" or inv.accepted_at is not None or inv.revoked_at is not None:
        raise HTTPException(status_code=404, detail="Invalid, revoked, expired, or already used invitation.")
    return {
        "target_role": inv.target_role,
        "mfa_required": inv.target_role != "DUTY_OFFICER",
        "status": inv.status,
    }


@app.post("/api/auth/invitations/accept", status_code=status.HTTP_204_NO_CONTENT, tags=["Auth"])
def accept_staff_invitation(
    req: AcceptInvitationRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    _check_rate_limit(db, f"invite-accept:ip:{_client_ip(request)}", 20)
    generic_err = HTTPException(status_code=400, detail="Invalid, revoked, expired, or already used invitation.")

    tok_digest = digest_token(req.token)
    query = db.query(StaffInvitation).filter(StaffInvitation.token_digest == tok_digest)
    if not IS_SQLITE:
        query = query.with_for_update()
    inv = query.first()
    if not inv or inv.status != "PENDING" or inv.accepted_at is not None or inv.revoked_at is not None:
        raise generic_err

    now = utcnow()
    if _utc_aware(inv.expires_at) < _utc_aware(now):
        inv.status = "EXPIRED"
        db.commit()
        raise generic_err

    # Recheck inviter is still active and authorized.
    inviter = db.query(User).filter(User.id == inv.inviter_user_id).first()
    if not inviter or not inviter.is_active or not inviter.is_verified:
        inv.status = "REVOKED"
        inv.revoked_at = now
        inv.revoked_reason = "Inviter is no longer active."
        db.commit()
        raise generic_err
    expected_role = _INVITE_TARGET_BY_ROLE.get(_effective_role(inviter.role))
    if expected_role != inv.target_role:
        raise generic_err

    # Reject pre-existing user account (never silently promote).
    if db.query(User).filter(func.lower(User.email) == inv.contact_normalized).first():
        raise generic_err

    # Duty Officers do NOT require MFA; Supervisors/Senior Officers/Admins still do.
    requires_mfa = inv.target_role != "DUTY_OFFICER"
    mfa_secret_enc = None
    if requires_mfa:
        if not req.mfa_secret or not req.totp_code or not verify_totp(req.mfa_secret, req.totp_code):
            raise HTTPException(status_code=422, detail="Invalid MFA enrollment verification code.")
        mfa_secret_enc = encrypt_mfa_secret(req.mfa_secret)

    if inv.target_role == "SUPERVISOR" and pick_global_supervisor(db) is not None:
        raise HTTPException(
            status_code=409,
            detail="An active Global Supervisor already exists. Use the Admin replacement workflow.",
        )

    salt = generate_salt()
    new_user = User(
        role=inv.target_role,
        email=inv.contact_normalized,
        mobile_number=None,
        name=req.name.strip(),
        district=inv.district,
        department_id=None if inv.target_role == "SUPERVISOR" else inv.department_id,
        taluka=inv.taluka or inv.district,
        salt=salt,
        password_hash=hash_secret(req.password, salt),
        is_active=True,
        is_verified=True,
        mfa_enabled=requires_mfa,
        mfa_secret=mfa_secret_enc,
        session_version=1,
        invited_by_user_id=inviter.id,
    )
    db.add(new_user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A Global Supervisor already exists or this account email is already registered.",
        )

    inv.status = "ACCEPTED"
    inv.accepted_at = now
    inv.accepted_user_id = new_user.id

    db.add(
        ManagerAssignment(
            user_id=new_user.id,
            manager_user_id=inviter.id,
            role=new_user.role,
            district=new_user.district,
            department_id=new_user.department_id,
            taluka=new_user.taluka,
            started_at=now,
        )
    )
    _record_account_audit(
        db,
        "STAFF_INVITATION_ACCEPTED",
        actor_user_id=new_user.id,
        actor_label=new_user.role,
        target_user_id=new_user.id,
        invitation_id=inv.invitation_id,
        detail=(
            f"Activated {new_user.role} with MFA enrolled."
            if requires_mfa
            else f"Activated {new_user.role} (no MFA required)."
        ),
    )
    sync_hf_principal_if_present(db, new_user)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/api/staff/invitations", tags=["Staff Management"])
def list_staff_invitations(
    manager: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    """Live invitations and subordinate officers for the signed-in manager."""
    manager_role = _effective_role(manager.role)
    target_role = _INVITE_TARGET_BY_ROLE[manager_role]
    inv_district = manager.district or "Nanded"

    inv_q = db.query(StaffInvitation).filter(StaffInvitation.target_role == target_role)
    if manager_role == "POLICY_ADMIN":
        inv_q = inv_q.filter(StaffInvitation.district == inv_district)
    else:
        inv_q = inv_q.filter(StaffInvitation.inviter_user_id == manager.id)
    invs = inv_q.order_by(StaffInvitation.created_at.desc()).limit(100).all()

    now_aware = _utc_aware(utcnow())
    inv_items = []
    for inv in invs:
        eff_status = inv.status
        if eff_status == "PENDING" and _utc_aware(inv.expires_at) and _utc_aware(inv.expires_at) < now_aware:
            eff_status = "EXPIRED"
        inv_items.append(
            {
                "invitation_id": inv.invitation_id,
                "email": inv.contact_normalized,
                "target_role": inv.target_role,
                "district": inv.district,
                "department_id": inv.department_id,
                "taluka": inv.taluka,
                "status": eff_status,
                "expires_at": format_iso(inv.expires_at),
                "accepted_at": format_iso(inv.accepted_at),
                "accepted_user_id": inv.accepted_user_id,
                "created_at": format_iso(inv.created_at),
            }
        )

    if target_role == "DUTY_OFFICER":
        off_q = db.query(User).filter(User.role.in_(["DUTY_OFFICER", "OFFICER"]))
        if manager.department_id:
            off_q = off_q.filter(User.department_id == manager.department_id)
    else:
        off_q = db.query(User).filter(User.role == target_role, User.district == inv_district)
    officers = off_q.order_by(User.id.desc()).all()

    return {
        "target_role": target_role,
        "officers": [
            {
                "user_id": u.id,
                "name": u.name,
                "email": u.email,
                "role": u.role,
                "district": u.district,
                "department_id": u.department_id,
                "taluka": u.taluka,
                "is_active": bool(u.is_active),
                "is_verified": bool(u.is_verified),
                "mfa_enabled": bool(u.mfa_enabled),
                "created_at": format_iso(u.created_at),
            }
            for u in officers
        ],
        "invitations": inv_items,
    }


@app.post("/api/staff/invitations/{invitation_id}/revoke", tags=["Staff Management"])
def revoke_staff_invitation(
    invitation_id: str,
    req: InvitationRevokeRequest,
    manager: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    inv = db.query(StaffInvitation).filter(StaffInvitation.invitation_id == invitation_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invitation not found.")
    if inv.inviter_user_id != manager.id and _effective_role(manager.role) != "POLICY_ADMIN":
        raise HTTPException(status_code=403, detail="Not authorized to revoke this invitation.")
    if inv.status != "PENDING":
        raise HTTPException(status_code=409, detail="Only pending invitations can be revoked.")
    inv.status = "REVOKED"
    inv.revoked_at = utcnow()
    inv.revoked_reason = req.reason.strip()
    _record_account_audit(
        db,
        "STAFF_INVITATION_REVOKED",
        actor_user_id=manager.id,
        invitation_id=inv.invitation_id,
        detail=req.reason.strip(),
    )
    db.commit()
    return {"invitation_id": inv.invitation_id, "status": inv.status}


@app.post("/api/staff/invitations/{invitation_id}/resend", response_model=StaffInvitationResponse, tags=["Staff Management"])
def resend_staff_invitation(
    invitation_id: str,
    request: Request,
    manager: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    inv = db.query(StaffInvitation).filter(StaffInvitation.invitation_id == invitation_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invitation not found.")
    if inv.inviter_user_id != manager.id:
        raise HTTPException(status_code=403, detail="Only the inviting manager can resend.")
    if inv.status != "PENDING":
        raise HTTPException(status_code=409, detail="Only pending invitations can be resent.")
    # Rotating token_digest invalidates the old token immediately.
    raw_tok, tok_digest = generate_opaque_token()
    inv.token_digest = tok_digest
    inv.expires_at = utcnow() + timedelta(hours=24)
    db.add(
        StaffInvitationInbox(
            recipient_contact=inv.contact_normalized,
            purpose="STAFF_INVITE",
            reference_id=inv.invitation_id,
            token_once=raw_tok,
        )
    )
    _record_account_audit(
        db,
        "STAFF_INVITATION_RESENT",
        actor_user_id=manager.id,
        invitation_id=inv.invitation_id,
        detail="Token rotated and expiry extended by 24h.",
    )
    db.commit()
    from urllib.parse import quote

    role_label = inv.target_role.replace("_", " ").title()
    base_url = _resolve_frontend_base(None, request)
    role_qs = f"&role={quote(inv.target_role, safe='')}"
    activation_url = f"{base_url}/#accept-invite?token={quote(raw_tok, safe='')}{role_qs}"
    expires_str = format_iso(inv.expires_at) or ""
    scope_bits = [f"District: {inv.district}"]
    if inv.department_id:
        scope_bits.append(f"Department: {inv.department_id}")
    if inv.taluka:
        scope_bits.append(f"Taluka: {inv.taluka}")
    subject = f"Sukrut Grievance Portal — {role_label} Invite ({inv.district})"
    setup_line = (
        "On the activation page, enter your name and create your password (min 10 characters). No MFA code is required.\n"
        if inv.target_role == "DUTY_OFFICER"
        else "On the activation page, set your password (min 10 characters) and link your 6-digit authenticator app (MFA).\n"
    )
    message_text = (
        f"Hello,\n\n"
        f"Your {role_label} invitation link has been refreshed on the Sukrut Grievance Redressal Portal.\n"
        f"{', '.join(scope_bits)}\n"
        f"Official Email (Login ID): {inv.contact_normalized}\n\n"
        f"Tap to activate your account (valid for 24 hours):\n{activation_url}\n\n"
        f"{setup_line}"
        f"Invite ID: {inv.invitation_id}"
    )
    whatsapp_url = f"https://wa.me/?text={quote(message_text, safe='')}"
    mailto_url = f"mailto:{quote(inv.contact_normalized, safe='@.')}?subject={quote(subject, safe='')}&body={quote(message_text, safe='')}"
    email_sent, email_note = _try_send_smtp_email(inv.contact_normalized, subject, message_text)
    return StaffInvitationResponse(
        invitation_id=inv.invitation_id,
        target_role=inv.target_role,
        district=inv.district,
        department_id=inv.department_id,
        taluka=inv.taluka,
        status=inv.status,
        expires_at=expires_str,
        activation_url=activation_url,
        whatsapp_url=whatsapp_url,
        mailto_url=mailto_url,
        message_text=message_text,
        email_sent=email_sent,
        email_note=email_note,
    )


@app.post("/api/staff/{user_id}/disable", tags=["Staff Management"])
def disable_staff_account(
    user_id: int,
    req: StaffDisableRequest,
    actor: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    target = db.query(User).filter(User.id == user_id).first()
    if not target or _effective_role(target.role) == "CITIZEN":
        raise HTTPException(status_code=404, detail="Staff account not found.")

    actor_role = _effective_role(actor.role)
    target_role = _effective_role(target.role)
    allowed_map = {
        "POLICY_ADMIN": {"POLICY_ADMIN", "SENIOR_OFFICER"},
        "SENIOR_OFFICER": {"SUPERVISOR", "DUTY_OFFICER"},
        "SUPERVISOR": {"DUTY_OFFICER"},
    }
    if target_role not in allowed_map.get(actor_role, set()):
        raise HTTPException(status_code=403, detail="Not authorized to disable this role.")

    if target_role == "POLICY_ADMIN":
        active_admins = db.query(func.count(User.id)).filter(User.role == "POLICY_ADMIN", User.is_active == True).scalar() or 0  # noqa: E712
        if active_admins <= 1:
            raise HTTPException(status_code=409, detail="Cannot disable the final active POLICY_ADMIN.")

    now = utcnow()
    target.is_active = False
    target.session_version = int(target.session_version or 1) + 1

    # Revoke pending invitations issued by departing manager (preserve subordinates!).
    pending_invs = (
        db.query(StaffInvitation)
        .filter(StaffInvitation.inviter_user_id == target.id, StaffInvitation.status == "PENDING")
        .all()
    )
    for pi in pending_invs:
        pi.status = "REVOKED"
        pi.revoked_at = now
        pi.revoked_reason = "Issuer account disabled."

    # Close active manager assignment record.
    active_assignments = (
        db.query(ManagerAssignment)
        .filter(ManagerAssignment.user_id == target.id, ManagerAssignment.ended_at.is_(None))
        .all()
    )
    for ma in active_assignments:
        ma.ended_at = now
        ma.end_reason = req.reason.strip()

    # Reassign open tickets assigned to departing user (never orphan work!).
    replacement_label = "Senior Escalation Queue"
    replacement_uid = None
    replacement_role = "SENIOR_OFFICER"
    if req.reassign_to_user_id is not None:
        rep = db.query(User).filter(User.id == req.reassign_to_user_id, User.is_active == True).first()  # noqa: E712
        if not rep or _effective_role(rep.role) not in _STAFF_ROLES:
            raise HTTPException(status_code=400, detail="Invalid replacement staff account.")
        replacement_label = rep.email or rep.name
        replacement_uid = rep.id
        replacement_role = _effective_role(rep.role)
    match_clauses = [GrievanceTicket.assigned_to_user_id == target.id]
    text_labels = [x for x in (target.email, target.name) if x]
    if text_labels:
        match_clauses.append(GrievanceTicket.assigned_officer.in_(text_labels))
    open_tickets = (
        db.query(GrievanceTicket)
        .filter(
            GrievanceTicket.status.notin_(["RESOLVED", "AUTO_RESOLVED", "CLOSED"]),
            or_(*match_clauses),
        )
        .all()
    )
    for tk in open_tickets:
        tk.assigned_officer = replacement_label
        tk.assigned_to_user_id = replacement_uid
        tk.assigned_role = replacement_role
        tk.assigned_at = now
        tk.updated_at = now

    _record_account_audit(
        db,
        "STAFF_ACCOUNT_DISABLED",
        actor_user_id=actor.id,
        target_user_id=target.id,
        detail=f"Disabled {target_role}; revoked {len(pending_invs)} pending invites; reassigned queue to {replacement_label}.",
    )
    sync_hf_principal_if_present(db, target)
    db.commit()
    return {
        "user_id": target.id,
        "is_active": False,
        "revoked_invitations": len(pending_invs),
        "reassigned_to": replacement_label,
    }


def _normalize_whatsapp_digits(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return None
    if len(digits) == 10:
        return "91" + digits
    if 11 <= len(digits) <= 15:
        return digits
    raise HTTPException(status_code=422, detail="WhatsApp number must be 10 digits or include country code (11-15 digits).")


def _try_send_smtp_email(to_email: str, subject: str, body: str) -> tuple[bool, str]:
    """Optional free SMTP sender (e.g. Gmail App Password / Brevo). Never raises."""
    host = os.getenv("SMTP_HOST", "").strip()
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASS", "").strip()
    if not (host and user and password):
        return False, "SMTP not configured — use WhatsApp, Email app, or Copy Message button (100% free)."
    try:
        import smtplib
        from email.message import EmailMessage

        port = int(os.getenv("SMTP_PORT", "587").strip() or "587")
        sender = os.getenv("SMTP_FROM", user).strip() or user
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = to_email
        msg.set_content(body)
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=10) as s:
                s.login(user, password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=10) as s:
                s.starttls()
                s.login(user, password)
                s.send_message(msg)
        return True, f"Invite email sent automatically to {to_email}."
    except Exception as exc:
        logger.warning("Optional SMTP invite send failed: %s", type(exc).__name__)
        return False, f"Auto-email failed ({type(exc).__name__}) — use WhatsApp, Email app, or Copy Message button."


def _resolve_frontend_base(req_origin: Optional[str], request: Request) -> str:
    candidate = (req_origin or request.headers.get("origin") or os.getenv("FRONTEND_URL") or "").strip().rstrip("/")
    if candidate.startswith(("http://", "https://")) and " " not in candidate:
        return candidate
    return "http://127.0.0.1:5500/frontend"


@app.get("/api/admin/senior-officers", tags=["Policy Admin"])
def list_senior_officers(
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    del admin
    officers = (
        db.query(User)
        .filter(User.role == "SENIOR_OFFICER")
        .order_by(User.id.desc())
        .all()
    )
    invs = (
        db.query(StaffInvitation)
        .filter(StaffInvitation.target_role == "SENIOR_OFFICER")
        .order_by(StaffInvitation.created_at.desc())
        .limit(50)
        .all()
    )
    now_aware = _utc_aware(utcnow())
    inv_items = []
    for inv in invs:
        eff_status = inv.status
        if eff_status == "PENDING" and _utc_aware(inv.expires_at) and _utc_aware(inv.expires_at) < now_aware:
            eff_status = "EXPIRED"
        inv_items.append(
            {
                "invitation_id": inv.invitation_id,
                "email": inv.contact_normalized,
                "district": inv.district,
                "status": eff_status,
                "expires_at": format_iso(inv.expires_at),
                "created_at": format_iso(inv.created_at),
            }
        )
    return {
        "officers": [
            {
                "user_id": u.id,
                "name": u.name,
                "email": u.email,
                "district": u.district,
                "is_active": bool(u.is_active),
                "is_verified": bool(u.is_verified),
                "mfa_enabled": bool(u.mfa_enabled),
                "created_at": format_iso(u.created_at),
            }
            for u in officers
        ],
        "invitations": inv_items,
    }


@app.post(
    "/api/admin/senior-officers/invite",
    response_model=SeniorOfficerInviteResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Policy Admin"],
)
def invite_senior_officer_admin(
    req: SeniorOfficerInviteRequest,
    request: Request,
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    from urllib.parse import quote

    _check_rate_limit(db, f"so-invite:ip:{_client_ip(request)}", 20)
    _check_rate_limit(db, f"so-invite:actor:{admin.id}", 15)

    email_norm = req.email.strip().lower()
    if "@" not in email_norm or "." not in email_norm.split("@", 1)[-1]:
        raise HTTPException(status_code=422, detail="Please enter a valid official email address.")
    if admin.email and admin.email.lower() == email_norm:
        raise HTTPException(status_code=409, detail="Self-invitation is not permitted.")

    inv_district = admin.district or "Nanded"
    if req.district and req.district.strip().lower() != inv_district.lower():
        raise HTTPException(status_code=403, detail="Cross-district invitation denied.")

    wa_digits = _normalize_whatsapp_digits(req.whatsapp_number)

    existing_user = db.query(User).filter(func.lower(User.email) == email_norm).first()
    if existing_user:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    now = utcnow()
    pending_dup = (
        db.query(StaffInvitation)
        .filter(
            StaffInvitation.contact_normalized == email_norm,
            StaffInvitation.target_role == "SENIOR_OFFICER",
            StaffInvitation.district == inv_district,
            StaffInvitation.status == "PENDING",
        )
        .first()
    )
    if pending_dup:
        if _utc_aware(pending_dup.expires_at) and _utc_aware(pending_dup.expires_at) < _utc_aware(now):
            pending_dup.status = "EXPIRED"
            db.flush()
        else:
            raise HTTPException(
                status_code=409,
                detail="A pending Senior Officer invitation already exists for this email. Revoke it first to resend.",
            )

    inv_id = f"INV-{uuid.uuid4().hex[:16]}"
    raw_tok, tok_digest = generate_opaque_token()
    expires_at = now + timedelta(hours=24)

    db.add(
        StaffInvitation(
            invitation_id=inv_id,
            idempotency_key=str(uuid.uuid4()),
            contact_normalized=email_norm,
            inviter_user_id=admin.id,
            target_role="SENIOR_OFFICER",
            district=inv_district,
            department_id=None,
            taluka=inv_district,
            token_digest=tok_digest,
            status="PENDING",
            expires_at=expires_at,
        )
    )
    db.add(
        StaffInvitationInbox(
            recipient_contact=email_norm,
            purpose="STAFF_INVITE",
            reference_id=inv_id,
            token_once=raw_tok,
        )
    )
    _record_account_audit(
        db,
        "SENIOR_OFFICER_INVITED_ADMIN_UI",
        actor_user_id=admin.id,
        actor_label="POLICY_ADMIN",
        invitation_id=inv_id,
        detail=f"Invited SENIOR_OFFICER for district={inv_district} (whatsapp_link={'yes' if wa_digits else 'no'}).",
    )
    db.commit()

    base_url = _resolve_frontend_base(req.frontend_origin, request)
    activation_url = f"{base_url}/#accept-invite?token={quote(raw_tok, safe='')}"
    display_name = req.name.strip()
    expires_str = format_iso(expires_at) or ""
    subject = f"Sukrut Grievance Portal — Senior Officer Invite ({inv_district})"
    message_text = (
        f"Hello {display_name},\n\n"
        f"You have been invited as a Senior Officer for {inv_district} District on the Sukrut Grievance Redressal Portal.\n\n"
        f"Official Email: {email_norm}\n"
        f"Activate your account (valid for 24 hours):\n{activation_url}\n\n"
        f"On the activation page, set your password (min 10 characters) and link your 6-digit authenticator app (MFA).\n"
        f"Invite ID: {inv_id}"
    )
    wa_target = wa_digits or ""
    whatsapp_url = (
        f"https://wa.me/{wa_target}?text={quote(message_text, safe='')}"
        if wa_digits
        else f"https://wa.me/?text={quote(message_text, safe='')}"
    )
    mailto_url = f"mailto:{quote(email_norm, safe='@.')}?subject={quote(subject, safe='')}&body={quote(message_text, safe='')}"
    email_sent, email_note = _try_send_smtp_email(email_norm, subject, message_text)

    return SeniorOfficerInviteResponse(
        invitation_id=inv_id,
        name=display_name,
        email=email_norm,
        district=inv_district,
        target_role="SENIOR_OFFICER",
        status="PENDING",
        expires_at=expires_str,
        activation_url=activation_url,
        whatsapp_url=whatsapp_url,
        mailto_url=mailto_url,
        message_text=message_text,
        email_sent=email_sent,
        email_note=email_note,
    )


def _validate_new_secret_for_role(role: str, new_secret: str) -> str:
    cleaned = (new_secret or "").strip()
    if _effective_role(role) == "CITIZEN":
        if not re.fullmatch(r"\d{4}", cleaned):
            raise HTTPException(status_code=422, detail="Citizen PIN must be exactly 4 digits.")
    else:
        if len(cleaned) < 10:
            raise HTTPException(status_code=422, detail="Password must be at least 10 characters.")
    return cleaned


@app.post("/api/auth/change-password", response_model=AuthResponse, tags=["Auth"])
def change_password(
    req: ChangePasswordRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _check_rate_limit(db, f"chgpw:ip:{_client_ip(request)}", 20)
    _check_rate_limit(db, f"chgpw:user:{user.id}", 10)

    if not verify_secret(req.current_secret.strip(), user.salt, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Current password / PIN is incorrect.")

    new_secret = _validate_new_secret_for_role(user.role, req.new_secret)
    if new_secret == req.current_secret.strip():
        raise HTTPException(status_code=422, detail="New password / PIN must be different from the current one.")

    new_salt = generate_salt()
    user.salt = new_salt
    user.password_hash = hash_secret(new_secret, new_salt)
    user.session_version = int(user.session_version or 1) + 1

    _record_account_audit(
        db,
        "PASSWORD_CHANGED",
        actor_user_id=user.id,
        actor_label=_effective_role(user.role),
        target_user_id=user.id,
        detail="User changed password/PIN and rotated session_version.",
    )
    db.commit()
    db.refresh(user)

    identifier_out = user.email if user.email else (user.mobile_number or "")
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        identifier=identifier_out,
        name=user.name,
        taluka=user.taluka,
        session_version=int(user.session_version or 1),
        district=user.district or "Nanded",
        department_id=user.department_id,
    )
    return AuthResponse(
        access_token=token,
        token_type="bearer",
        role=user.role,
        identifier=identifier_out,
        name=user.name,
        taluka=user.taluka,
        district=user.district or "Nanded",
        department_id=user.department_id,
    )


@app.post("/api/auth/forgot-password", response_model=ForgotPasswordResponse, tags=["Auth"])
def forgot_password(
    req: ForgotPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    from urllib.parse import quote

    ident = req.identifier.strip()
    _check_rate_limit(db, f"forgot:ip:{_client_ip(request)}", 20)
    _check_rate_limit(db, f"forgot:id:{ident.lower()}", 8)

    if "@" in ident:
        user = db.query(User).filter(func.lower(User.email) == ident.lower()).first()
    else:
        mobile = re.sub(r"\D", "", ident)
        user = db.query(User).filter(User.mobile_number == mobile).first() if mobile else None

    if not user or not user.is_active:
        return ForgotPasswordResponse(
            status="ok",
            message="If an active account matches that email / mobile number, a reset link has been generated.",
        )

    now = utcnow()
    # Invalidate older unused tokens for this user
    db.query(PasswordResetToken).filter(
        PasswordResetToken.user_id == user.id,
        PasswordResetToken.used_at.is_(None),
    ).update({"used_at": now})

    raw_tok, tok_digest = generate_opaque_token()
    expires_at = now + timedelta(minutes=15)
    db.add(
        PasswordResetToken(
            user_id=user.id,
            token_digest=tok_digest,
            expires_at=expires_at,
        )
    )
    _record_account_audit(
        db,
        "PASSWORD_RESET_REQUESTED",
        target_user_id=user.id,
        actor_label=_effective_role(user.role),
        detail="Single-use password/PIN reset token issued (15 min TTL).",
    )
    db.commit()

    base_url = _resolve_frontend_base(req.frontend_origin, request)
    reset_url = f"{base_url}/#reset-password?token={quote(raw_tok, safe='')}"
    email_sent, email_note = False, ""
    if user.email:
        subject = "Sukrut Grievance Portal — Password Reset Request"
        body = (
            f"Hello {user.name},\n\n"
            f"A password reset was requested for your Sukrut account ({user.email}).\n"
            f"Reset link (valid for 15 minutes):\n{reset_url}\n\n"
            f"If you did not request this, you can safely ignore this message."
        )
        email_sent, email_note = _try_send_smtp_email(user.email, subject, body)

    expose_demo_token = os.getenv("RESET_RETURN_TOKEN_FOR_DEMO", "1").strip() == "1"
    acct_type = "CITIZEN" if _effective_role(user.role) == "CITIZEN" else "OFFICER"
    return ForgotPasswordResponse(
        status="ok",
        message="Password / PIN reset token generated. It expires in 15 minutes.",
        account_type=acct_type,
        mfa_required=(bool(user.mfa_enabled) and _effective_role(user.role) != "DUTY_OFFICER"),
        expires_at=format_iso(expires_at),
        reset_token=raw_tok if expose_demo_token else None,
        reset_url=reset_url if expose_demo_token else None,
        email_sent=email_sent,
        email_note=email_note,
    )


@app.post("/api/auth/reset-password", tags=["Auth"])
def reset_password(
    req: ResetPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    _check_rate_limit(db, f"resetpw:ip:{_client_ip(request)}", 20)
    tok_digest = digest_token(req.token.strip())
    rec = db.query(PasswordResetToken).filter(PasswordResetToken.token_digest == tok_digest).first()
    now = utcnow()
    if not rec or rec.used_at is not None or (_utc_aware(rec.expires_at) and _utc_aware(rec.expires_at) < _utc_aware(now)):
        raise HTTPException(status_code=400, detail="Invalid or expired reset token.")

    user = db.query(User).filter(User.id == rec.user_id).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token.")

    if user.mfa_enabled and _effective_role(user.role) != "DUTY_OFFICER":
        if not req.totp_code or not verify_totp(user.mfa_secret or "", req.totp_code):
            raise HTTPException(status_code=422, detail="Valid 6-digit MFA authenticator code is required for this account.")

    new_secret = _validate_new_secret_for_role(user.role, req.new_secret)
    new_salt = generate_salt()
    user.salt = new_salt
    user.password_hash = hash_secret(new_secret, new_salt)
    user.session_version = int(user.session_version or 1) + 1
    rec.used_at = now

    _record_account_audit(
        db,
        "PASSWORD_RESET_COMPLETED",
        actor_user_id=user.id,
        actor_label=_effective_role(user.role),
        target_user_id=user.id,
        detail="User reset password/PIN via single-use token and rotated session_version.",
    )
    db.commit()
    return {
        "status": "ok",
        "message": "Your password / PIN has been reset. You can now sign in with the new one.",
    }


@app.post("/api/auth/logout", tags=["Auth"])
def logout():
    return {"message": "Logged out. Please discard your client access token."}


# --- Categories ---

@app.get("/api/categories", response_model=List[CategoryItem], tags=["Categories"])
def list_categories(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    cats = db.query(CategoryMaster).order_by(CategoryMaster.category_id.asc()).all()
    return [
        CategoryItem(
            category_id=c.category_id,
            category_name=c.category_name,
            subcategory_name=c.subcategory_name,
            department_id=c.department_id,
            department_name=c.department_name,
            sla_days=c.sla_days,
            sensitive=bool(c.sensitive),
            identity_hiding=bool(c.identity_hiding),
            default_priority=c.default_priority or "MEDIUM",
            auto_resolve_eligible=bool(c.auto_resolve_eligible),
            policy_note=c.policy_note,
        )
        for c in cats
    ]


# --- Citizen Flow ---

def _build_draft_payload(intake: Dict[str, Any], db: Session, categories: list) -> GrievanceDraftResponse:
    cat_by_id = {c.category_id: c for c in categories}
    category = cat_by_id.get(intake["category_id"]) or categories[0]
    related_category_ids = [
        c.category_id
        for c in categories
        if c.department_id == category.department_id and c.category_id != category.category_id
    ]
    if intake.get("secondary_category_id") and intake["secondary_category_id"] not in related_category_ids:
        related_category_ids.append(intake["secondary_category_id"])
    clean_query = strip_adversarial_clauses(f"{intake['masked_text']} {intake.get('english_summary', '')}").strip()
    rag_query = clean_query or f"{intake['masked_text']} {intake.get('english_summary', '')}".strip()
    is_generic_fallback = category.category_id == "C028"
    rag_out = run_rag_agent(
        rag_query,
        category_id=None if is_generic_fallback else category.category_id,
        related_category_ids=[] if is_generic_fallback else related_category_ids,
        taluka=intake.get("taluka"),
    )
    if rag_out.get("tainted_cases_neutralized"):
        record_security_event(
            db=db,
            event_type="RAG_INJECTION_NEUTRALIZED",
            blocked_action="RETRIEVED_CASE_DIRECTIVE_NEUTRALIZED",
            reason=f"Neutralized {rag_out['tainted_cases_neutralized']} tainted retrieved historical precedent(s).",
            actor_role="SYSTEM",
            categories=["INSTRUCTION_OVERRIDE"],
            severity="HIGH",
            outcome="NEUTRALIZED",
        )
    cluster_id, dup_count = find_duplicate_cluster(db, category.category_id, intake["taluka"], intake["masked_text"])
    gate = run_policy_and_predictive_gate(
        category=category,
        confidence=intake["confidence"],
        urgency=intake["urgency"],
        affected_pop=intake.get("affected_population", "Neighborhood"),
        rag_avg_days=rag_out["avg_resolution_days"],
        cluster_size=dup_count,
    )
    similar = [
        SimilarCaseSchema(
            grievance_id=c["grievance_id"],
            similarity_score=float(c["similarity_score"]),
            resolution_text=c["resolution_text"],
            resolution_days=float(c["resolution_days"]),
        )
        for c in rag_out["similar_cases"]
    ]
    # Apply active policy (V2-V4) so Review shows the real live department and SLA.
    eff_dept_id = category.department_id
    eff_dept_name = category.department_name or "District Grievance Coordination Cell"
    eff_sla_hours = int(gate["estimated_sla_hours"])
    policy_ver_used = "V1"
    active_vid, active_vnum, active_tables = _get_active_policy_tables(db)
    if active_tables is not None and category.category_id in active_tables[2]:
        from app.extensions import policy as policy_mod

        policy_ver_used = active_vid or "V1"
        if active_vnum >= 2:
            ev = policy_mod.evaluate(
                active_tables,
                category.category_id,
                intake["taluka"],
                datetime.now(timezone.utc),
                {},
            )
            eff_dept_id = ev["dept"]
            if ev["dept"] in active_tables[0]:
                eff_dept_name = active_tables[0][ev["dept"]]["name"]
            else:
                _, eff_dept_name = resolve_department(db, eff_dept_id, eff_dept_name)
            due_delta_h = int(round((ev["due"] - datetime.now(timezone.utc)).total_seconds() / 3600.0))
            if due_delta_h > 0:
                eff_sla_hours = due_delta_h

    # Preview linked multi-department tasks (Extension 03) right on the Review screen.
    validated_ai_plan, _ = validate_ai_task_plan(db, intake.get("ai_tasks"))
    planned_tasks: List[Dict[str, Any]] = []
    if len(validated_ai_plan) >= 2:
        id_to_dept = {}
        for p in validated_ai_plan:
            pdid, pdname = resolve_department(db, p["department_id"])
            id_to_dept[p["local_id"]] = pdname
        for p in validated_ai_plan:
            sdid, sdname = resolve_department(db, p["department_id"])
            dep_names = [id_to_dept[d] for d in p["depends_on"] if d in id_to_dept]
            planned_tasks.append({
                "task_id": p["local_id"],
                "department_id": sdid,
                "department_name": sdname,
                "title": p["title"],
                "description": p["description"],
                "priority": p["priority"],
                "status": "BLOCKED" if p["depends_on"] else "READY",
                "depends_on": list(p["depends_on"]),
                "blocked_by_departments": dep_names,
                "blocked_by_department": " & ".join(dep_names) if dep_names else None,
                "readiness_condition": p.get("readiness_condition"),
            })
    else:
        multi_specs = detect_multi_departments(
            f"{intake['masked_text']} {intake.get('ai_summary', '')}",
            eff_dept_id,
        )
        if multi_specs:
            grp_to_name: Dict[str, str] = {}
            grp_to_local: Dict[str, str] = {}
            for idx, s in enumerate(multi_specs, start=1):
                _, sdname = resolve_department(db, s["department_id"], eff_dept_name if s["department_id"] == eff_dept_id else None)
                grp_to_name[s["group"]] = sdname
                grp_to_local[s["group"]] = f"T{idx}"
            for idx, s in enumerate(multi_specs, start=1):
                sdid, sdname = resolve_department(db, s["department_id"], eff_dept_name if s["department_id"] == eff_dept_id else None)
                dep_grps = s.get("depends_on_groups") or []
                dep_ids = [grp_to_local[g] for g in dep_grps if g in grp_to_local]
                dep_names = [grp_to_name[g] for g in dep_grps if g in grp_to_name]
                is_blocked = bool(dep_ids)
                planned_tasks.append({
                    "task_id": f"T{idx}",
                    "department_id": sdid,
                    "department_name": sdname,
                    "title": s["title"],
                    "description": s["description"],
                    "priority": s["priority"],
                    "status": "BLOCKED" if is_blocked else "READY",
                    "depends_on": dep_ids,
                    "blocked_by_departments": dep_names,
                    "blocked_by_department": " & ".join(dep_names) if dep_names else None,
                    "readiness_condition": s.get("readiness_condition"),
                })

    return GrievanceDraftResponse(
        masked_text=intake["masked_text"],
        category_id=category.category_id,
        department=eff_dept_name,
        taluka=intake["taluka"],
        summary=intake["ai_summary"],
        priority=gate["priority"],
        estimated_sla_hours=eff_sla_hours,
        duplicate_cluster_id=cluster_id,
        duplicate_count=dup_count,
        suggested_sop=rag_out["suggested_sop"],
        similar_cases=similar,
        locality=intake.get("locality", "Unspecified"),
        urgency=intake.get("urgency", "Medium"),
        confidence=intake.get("confidence", 0.0),
        detected_language=intake.get("detected_language", "English"),
        missing_details=intake.get("missing_details", []),
        requires_citizen_confirmation=True,
        ai_offline=bool(intake.get("ai_offline", False)),
        draft_source=str(intake.get("draft_source", "gemini")),
        ai_warning=intake.get("ai_warning"),
        secondary_category_id=intake.get("secondary_category_id"),
        policy_version=policy_ver_used,
        is_multi_department=len(planned_tasks) >= 2,
        planned_tasks=planned_tasks,
        original_complaint_text=intake.get("original_complaint_text"),
        original_language=intake.get("original_language") or intake.get("detected_language", "English"),
        translated_complaint_text=intake.get("translated_complaint_text"),
        translation_status=intake.get("translation_status", "NOT_NEEDED"),
        translation_provider=intake.get("translation_provider", "none"),
    )


@app.post("/api/grievances/draft", response_model=GrievanceDraftResponse, tags=["Grievances"])
def draft_grievance(
    req: GrievanceDraftRequest,
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    categories = db.query(CategoryMaster).all()
    if not categories:
        raise HTTPException(status_code=500, detail="Category master table is empty.")

    adv = detect_adversarial_intent(req.raw_text)
    if adv["detected"]:
        record_security_event(
            db=db,
            event_type="PROMPT_INJECTION_DETECTED",
            blocked_action="DRAFT_UNTRUSTED_INSTRUCTIONS_IGNORED",
            reason=f"Untrusted instruction attempt detected in draft intake: {', '.join(adv['categories'])}. Preserving legitimate complaint text as data only.",
            actor_user_id=user.id,
            actor_role=user.role,
            categories=adv["categories"],
            severity=adv["severity"],
            outcome="IGNORED_UNTRUSTED_INSTRUCTIONS",
        )

    intake = run_intake_agent(
        raw_text=req.raw_text,
        language_hint=req.language,
        categories=categories,
        known_localities=_known_localities(db, req.taluka),
        taluka_hint=req.taluka,
    )
    return _build_draft_payload(intake, db, categories)


_ALLOWED_AUDIO_EXTS = {".webm", ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".mp4"}
_MAX_AUDIO_BYTES = 10 * 1024 * 1024


@app.post("/api/grievances/draft/audio", response_model=AudioDraftResponse, tags=["Grievances"])
async def draft_grievance_audio(
    file: UploadFile = File(...),
    language: str = Form(default="en"),
    taluka: str = Form(default="Nanded"),
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    filename = (file.filename or "audio.webm").lower()
    ext = os.path.splitext(filename)[1]
    mime = (file.content_type or "audio/webm").lower()
    if ext not in _ALLOWED_AUDIO_EXTS and not mime.startswith("audio/"):
        raise HTTPException(status_code=400, detail="Unsupported audio format. Allowed: webm, mp3, wav, m4a, ogg, flac, mp4.")
    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Uploaded audio file is empty.")
    if len(audio_bytes) > _MAX_AUDIO_BYTES:
        raise HTTPException(status_code=400, detail="Audio file exceeds 10 MB limit.")

    categories = db.query(CategoryMaster).all()
    if not categories:
        raise HTTPException(status_code=500, detail="Category master table is empty.")

    intake = run_intake_agent(
        raw_text="",
        language_hint=language,
        categories=categories,
        audio_bytes=audio_bytes,
        audio_mime=mime if mime.startswith("audio/") else "audio/webm",
        known_localities=_known_localities(db, taluka),
        taluka_hint=taluka,
    )
    if intake.get("audio_unavailable"):
        raise HTTPException(
            status_code=503,
            detail="Audio transcription is temporarily unavailable (Gemini and Groq Whisper unavailable).",
        )
    transcript_txt = str(intake.get("transcript") or intake.get("masked_text") or "")
    adv_audio = detect_adversarial_intent(transcript_txt)
    if adv_audio["detected"]:
        record_security_event(
            db=db,
            event_type="PROMPT_INJECTION_DETECTED",
            blocked_action="AUDIO_TRANSCRIPT_UNTRUSTED_INSTRUCTIONS_IGNORED",
            reason=f"Audio transcript contained untrusted instructions: {', '.join(adv_audio['categories'])}.",
            actor_user_id=user.id,
            actor_role=user.role,
            categories=adv_audio["categories"],
            severity=adv_audio["severity"],
            outcome="IGNORED_UNTRUSTED_INSTRUCTIONS",
        )
    draft = _build_draft_payload(intake, db, categories)
    return AudioDraftResponse(
        **draft.model_dump(),
        transcript=intake.get("transcript", draft.masked_text),
        transcription_source=intake.get("transcription_source", "gemini"),
    )


@app.post("/api/grievances/submit", response_model=GrievanceSubmitResponse, status_code=status.HTTP_201_CREATED, tags=["Grievances"])
def submit_grievance(
    req: GrievanceSubmitRequest,
    response: Response,
    background_tasks: BackgroundTasks,
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    idem_key = (idempotency_key_header or req.idempotency_key or "").strip() or None
    if idem_key:
        existing = (
            db.query(GrievanceTicket)
            .filter(GrievanceTicket.idempotency_key == idem_key)
            .first()
        )
        if existing:
            if existing.citizen_user_id != user.id:
                raise HTTPException(status_code=409, detail="Idempotency key conflict.")
            # Reject key reuse when core complaint payload differs.
            incoming_orig = (req.original_complaint_text or req.raw_text or "").strip()
            stored_orig = (existing.original_complaint_text or existing.raw_text or "").strip()
            same_text = stored_orig == incoming_orig or (existing.raw_text or "").strip() == (req.raw_text or "").strip()
            same_cat = (existing.category_id or "").strip() == (req.category_id or "").strip()
            same_taluka = (existing.taluka or "").strip().lower() == (req.taluka or "").strip().lower()
            if not (same_text and same_cat and same_taluka):
                raise HTTPException(
                    status_code=409,
                    detail="Idempotency key conflict: key was already used with a different complaint payload.",
                )
            response.status_code = status.HTTP_200_OK
            return GrievanceSubmitResponse(
                grievance_id=existing.grievance_id,
                status=existing.status,
                priority=existing.priority,
                department=existing.department or "",
                taluka=existing.taluka or "",
                sla_deadline=format_iso(existing.sla_deadline),
                created_at=format_iso(existing.created_at) or "",
                message="Duplicate submission prevented; returning original grievance reference.",
                idempotency_key=idem_key,
                duplicate_prevented=True,
                last_synced_at=format_iso(existing.last_synced_at or existing.created_at),
            )

    category = db.query(CategoryMaster).filter(CategoryMaster.category_id == req.category_id).first()
    if not category:
        raise HTTPException(status_code=400, detail=f"Unknown category_id: {req.category_id}")

    # Optional Idempotency-Key for offline retry: re-return the existing ticket created from same draft.
    if req.draft_id:
        draft = db.query(CitizenDraft).filter(CitizenDraft.draft_id == req.draft_id).first()
        if not draft or draft.citizen_user_id != user.id:
            raise HTTPException(status_code=404, detail="Draft not found.")
        if draft.status == "SUBMITTED" and draft.submitted_grievance_id:
            existing_t = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == draft.submitted_grievance_id).first()
            if existing_t:
                response.status_code = status.HTTP_200_OK
                return GrievanceSubmitResponse(
                    grievance_id=existing_t.grievance_id,
                    status=existing_t.status,
                    priority=existing_t.priority,
                    department=existing_t.department or "",
                    taluka=existing_t.taluka or "",
                    sla_deadline=format_iso(existing_t.sla_deadline),
                    created_at=format_iso(existing_t.created_at) or "",
                    message="Grievance already submitted (idempotent retry).",
                    idempotency_key=existing_t.idempotency_key,
                    duplicate_prevented=True,
                    last_synced_at=format_iso(existing_t.last_synced_at or existing_t.created_at),
                )

    original_raw = (req.original_complaint_text or req.raw_text).strip()
    if req.translated_complaint_text and req.translation_status in ("COMPLETED", "NOT_NEEDED"):
        tx = {
            "original_text": original_raw,
            "original_language": req.original_language or req.language or "English",
            "translated_text": req.translated_complaint_text.strip(),
            "translation_status": req.translation_status,
            "translation_provider": req.translation_provider or "none",
        }
    else:
        tx = translate_complaint_to_english(original_raw, language_hint=req.language)

    canonical_english = tx["translated_text"] or original_raw
    masked = mask_pii(canonical_english)
    original_masked = mask_pii(original_raw)
    now = utcnow()
    active_vid, active_vnum, active_tables = _get_active_policy_tables(db)
    submitted_answers: Dict[str, Any] = dict(req.answers or {})
    missing_fields: List[str] = []
    policy_ver_used = "V1"
    eff_dept_id = category.department_id
    eff_dept_name = category.department_name or req.department
    is_protected = bool(category.sensitive or category.identity_hiding)
    initial_status = "HUMAN_REVIEW" if (is_protected or not category.auto_resolve_eligible) else "OPEN"
    sla_deadline = now + timedelta(hours=int(req.estimated_sla_hours or (category.sla_days * 24)))

    if active_tables is not None and category.category_id in active_tables[2]:
        from app.extensions import policy as policy_mod

        field_defs = active_tables[1]
        for fk, fval in submitted_answers.items():
            if fk not in field_defs:
                raise HTTPException(status_code=422, detail=f"Unknown policy field: {fk}")
            if not policy_mod.valid(field_defs[fk], fval):
                raise HTTPException(
                    status_code=422,
                    detail=f"Invalid value type or range for field '{fk}' ({field_defs[fk]['kind']}).",
                )
        ev = policy_mod.evaluate(
            active_tables,
            category.category_id,
            req.taluka.strip(),
            _utc_aware(now) or datetime.now(timezone.utc),
            submitted_answers,
        )
        missing_fields = list(ev["missing"])
        policy_ver_used = active_vid or "V1"
        has_local_override = (category.category_id, req.taluka.strip()) in (active_tables[3] or {})
        if active_vnum >= 2 or has_local_override or _has_active_live_patches(db):
            eff_dept_id = ev["dept"]
            if ev["dept"] in active_tables[0]:
                eff_dept_name = active_tables[0][ev["dept"]]["name"]
            is_protected = bool(ev["protected"])
            initial_status = "HUMAN_REVIEW" if ev["review"] else "OPEN"
            sla_deadline = ev["due"].replace(tzinfo=None) if IS_SQLITE else ev["due"]
        elif ev["review"]:
            initial_status = "HUMAN_REVIEW"

    raw_stored = masked if is_protected else canonical_english
    original_stored = original_masked if is_protected else original_raw
    contact_stored = f"HIDDEN:{user.mobile_number or user.email or user.id}" if is_protected else (user.mobile_number or user.email)

    cluster_id, dup_count = find_duplicate_cluster(db, category.category_id, req.taluka, masked)
    final_cluster_id = req.duplicate_cluster_id or cluster_id

    gid = _generate_grievance_id(db)

    req_pri = (req.priority or category.default_priority or "MEDIUM").strip().upper()
    if req_pri not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        req_pri = (category.default_priority or "MEDIUM").upper()

    ticket = GrievanceTicket(
        grievance_id=gid,
        citizen_user_id=user.id,
        citizen_name=user.name,
        citizen_contact=contact_stored,
        language=tx["original_language"] or req.language or "English",
        raw_text=raw_stored,
        masked_text=masked,
        original_complaint_text=original_stored,
        original_language=tx["original_language"],
        translated_complaint_text=tx["translated_text"] or None,
        translation_status=tx["translation_status"],
        translation_provider=tx["translation_provider"],
        ai_summary=mask_pii(req.summary),
        category_id=category.category_id,
        department_id=eff_dept_id,
        department=eff_dept_name,
        assigned_officer=category.default_assignee,
        taluka=req.taluka.strip(),
        locality=(req.locality or "Unspecified").strip() or "Unspecified",
        priority=req_pri,
        confidence=float(req.confidence) if req.confidence is not None else 0.0,
        status=initial_status,
        policy_gate_reason="Mandatory human review (sensitive/protected category)" if is_protected else "Routed via AI draft confirmation",
        suggested_sop=req.suggested_sop or "",
        incident_cluster_id=final_cluster_id,
        duplicate_count=dup_count,
        estimated_sla_hours=req.estimated_sla_hours,
        sla_deadline=sla_deadline,
        resolution_notes="",
        rag_indexed=False,
        policy_version=policy_ver_used,
        missing_fields_json=missing_fields,
        answers_json=submitted_answers,
        idempotency_key=idem_key,
        last_synced_at=now,
        needs_human_attention=(initial_status == "HUMAN_REVIEW"),
        created_at=now,
        updated_at=now,
    )
    # Atomically transfer citizen draft ISSUE attachments onto the new grievance.
    if req.draft_id:
        draft_obj = db.query(CitizenDraft).filter(CitizenDraft.draft_id == req.draft_id, CitizenDraft.citizen_user_id == user.id).first()
        if draft_obj:
            draft_atts = db.query(Attachment).filter(Attachment.draft_id == req.draft_id).all()
            for da in draft_atts:
                da.draft_id = None
                da.grievance_id = gid
            draft_obj.status = "SUBMITTED"
            draft_obj.submitted_grievance_id = gid
            draft_obj.updated_at = now
    if not IS_SQLITE:
        try:
            from app.extensions.v1_bridge import hf_sync_new_host_grievance

            hf_sync_new_host_grievance(db, ticket, actor_uid=str(user.id), raw_report=raw_stored, answers=submitted_answers)
        except Exception:
            pass
    try:
        db.add(ticket)
        db.commit()
    except IntegrityError:
        db.rollback()
        if idem_key:
            existing = db.query(GrievanceTicket).filter(GrievanceTicket.idempotency_key == idem_key).first()
            if existing and existing.citizen_user_id == user.id:
                response.status_code = status.HTTP_200_OK
                return GrievanceSubmitResponse(
                    grievance_id=existing.grievance_id,
                    status=existing.status,
                    priority=existing.priority,
                    department=existing.department or "",
                    taluka=existing.taluka or "",
                    sla_deadline=format_iso(existing.sla_deadline),
                    created_at=format_iso(existing.created_at) or "",
                    message="Duplicate submission prevented; returning original grievance reference.",
                    idempotency_key=idem_key,
                    duplicate_prevented=True,
                    last_synced_at=format_iso(existing.last_synced_at or existing.created_at),
                )
        raise HTTPException(status_code=409, detail="Submission conflict; please retry.")
    db.refresh(ticket)

    if req.draft_id:
        draft_row = (
            db.query(CitizenDraft)
            .filter(CitizenDraft.draft_id == req.draft_id, CitizenDraft.citizen_user_id == user.id)
            .first()
        )
        if draft_row:
            draft_row.status = "SUBMITTED"
            draft_row.updated_at = now
            db.commit()

    log_ai_action(
        db=db,
        grievance_id=gid,
        action_type="TICKET_SUBMITTED",
        confidence=1.0,
        reasoning=f"Submitted to {ticket.department} with status={initial_status}, cluster={final_cluster_id}.",
        actor="CITIZEN_PORTAL",
    )

    adv_sub = detect_adversarial_intent(f"{original_raw}\n{canonical_english}")
    if adv_sub["detected"]:
        record_security_event(
            db=db,
            event_type="PROMPT_INJECTION_DETECTED",
            blocked_action="SUBMIT_UNTRUSTED_INSTRUCTIONS_IGNORED",
            reason=f"Submitted complaint contained untrusted directive pattern(s): {', '.join(adv_sub['categories'])}. Ticket created cleanly as {initial_status} with no privilege change.",
            actor_user_id=user.id,
            actor_role=user.role,
            grievance_id=gid,
            categories=adv_sub["categories"],
            severity=adv_sub["severity"],
            outcome="IGNORED_UNTRUSTED_INSTRUCTIONS",
        )

    linked_tasks = auto_create_multi_dept_tasks(db, ticket, ai_tasks=req.ai_planned_tasks)
    ai_dept_id_val = (req.ai_suggested_department_id or "").strip().upper() or category.department_id
    ai_dept_name_val = (req.ai_suggested_department or "").strip() or category.department_name or req.department
    ai_dept_exists, _, _ = get_department_info(db, ai_dept_id_val)
    policy_override_applied = bool(
        eff_dept_id
        and ai_dept_id_val
        and ai_dept_exists
        and not departments_match(eff_dept_id, ai_dept_id_val)
    )
    assign_ticket_on_submit(
        db=db,
        ticket=ticket,
        linked_tasks=linked_tasks,
        confidence=req.confidence,
        draft_source=req.draft_source,
        secondary_category_id=req.secondary_category_id,
        is_protected=is_protected,
        missing_owner=(not bool(ticket.department_id)),
        ai_suggested_department_id=ai_dept_id_val,
        ai_suggested_department=ai_dept_name_val,
        ai_error=bool(req.ai_error),
        policy_override=policy_override_applied,
        now=now,
    )
    db.commit()
    db.refresh(ticket)
    submit_msg = "Grievance submitted and routed successfully."
    if linked_tasks:
        dept_names = ", ".join(t.department_name for t in linked_tasks)
        blocked_count = sum(1 for t in linked_tasks if t.status == "BLOCKED")
        submit_msg = (
            f"Grievance submitted and split into {len(linked_tasks)} linked department tasks "
            f"({dept_names})"
            + (f" — {blocked_count} task(s) waiting on prerequisites." if blocked_count else ".")
        )

    background_tasks.add_task(_bg_dispatch_webhook, gid, category.department_id, "TICKET_SUBMITTED")

    return GrievanceSubmitResponse(
        grievance_id=gid,
        status=ticket.status,
        priority=ticket.priority,
        department=ticket.department or "",
        taluka=ticket.taluka or "",
        sla_deadline=format_iso(ticket.sla_deadline),
        created_at=format_iso(ticket.created_at) or "",
        message=submit_msg,
        idempotency_key=idem_key,
        duplicate_prevented=False,
        last_synced_at=format_iso(ticket.last_synced_at),
    )


@app.get("/api/grievances/my", response_model=CitizenTicketListResponse, tags=["Grievances"])
def my_grievances(user: User = Depends(require_citizen), db: Session = Depends(get_db)):
    tickets = (
        db.query(GrievanceTicket)
        .filter(GrievanceTicket.citizen_user_id == user.id)
        .order_by(GrievanceTicket.created_at.desc())
        .all()
    )
    return CitizenTicketListResponse(
        total=len(tickets),
        tickets=[_to_citizen_item(t, progress=compute_grievance_task_progress(db, t.grievance_id)) for t in tickets],
    )


# --- Extension 05: Draft Persistence (must precede /api/grievances/{grievance_id}) ---

def _to_draft_item(d: CitizenDraft) -> DraftItemResponse:
    return DraftItemResponse(
        draft_id=d.draft_id,
        language=d.language or "en",
        taluka=d.taluka or "Nanded",
        category_id=d.category_id or "",
        custom_category=d.custom_category or "",
        area_type=d.area_type or "",
        locality=d.locality or "",
        raw_text=d.raw_text or "",
        attachment_meta=d.attachment_meta_json if isinstance(d.attachment_meta_json, dict) else {},
        status=d.status or "SAVED",
        rev=int(getattr(d, "rev", 1) or 1),
        attachment_ids=[],
        last_saved_at=format_iso(d.last_saved_at or d.updated_at) or "",
        created_at=format_iso(d.created_at) or "",
    )


def _upsert_draft(
    db: Session,
    req: DraftSaveRequest,
    citizen_user_id: Optional[int],
    client_token: Optional[str],
) -> CitizenDraft:
    now = utcnow()
    draft: Optional[CitizenDraft] = None
    if req.draft_id:
        q = db.query(CitizenDraft).filter(CitizenDraft.draft_id == req.draft_id, CitizenDraft.status == "SAVED")
        if citizen_user_id is not None:
            q = q.filter(CitizenDraft.citizen_user_id == citizen_user_id)
        elif client_token:
            q = q.filter(CitizenDraft.client_token == client_token)
        draft = q.first()

    if draft is None:
        draft = CitizenDraft(
            draft_id=f"DRF-{uuid.uuid4().hex[:10].upper()}",
            citizen_user_id=citizen_user_id,
            client_token=client_token,
            status="SAVED",
            created_at=now,
        )
        db.add(draft)

    draft.language = req.language or "en"
    draft.taluka = req.taluka or "Nanded"
    draft.category_id = req.category_id or ""
    draft.custom_category = (req.custom_category or "")[:255]
    draft.area_type = (req.area_type or "")[:32]
    draft.locality = (req.locality or "")[:255]
    draft.raw_text = req.raw_text or ""
    if isinstance(req.answers_json, dict) and req.answers_json:
        draft.answers_json = req.answers_json
    draft.attachment_meta_json = req.attachment_meta if isinstance(req.attachment_meta, dict) else {}
    draft.last_saved_at = now
    draft.updated_at = now
    db.commit()
    db.refresh(draft)
    return draft


@app.post("/api/grievances/drafts", response_model=DraftItemResponse, status_code=status.HTTP_201_CREATED, tags=["Drafts & Media"])
def save_citizen_draft(
    req: DraftSaveRequest,
    response: Response,
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    """Save or update an unfinished grievance draft for an authenticated citizen."""
    if req.draft_id:
        response.status_code = status.HTTP_200_OK
    draft = _upsert_draft(db, req, citizen_user_id=user.id, client_token=None)
    return _to_draft_item(draft)


@app.get("/api/grievances/drafts", response_model=List[DraftItemResponse], tags=["Drafts"])
def list_citizen_drafts(
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(CitizenDraft)
        .filter(CitizenDraft.citizen_user_id == user.id, CitizenDraft.status == "SAVED")
        .order_by(CitizenDraft.last_saved_at.desc())
        .all()
    )
    return [_to_draft_item(d) for d in rows]


@app.delete("/api/grievances/drafts/{draft_id}", tags=["Drafts"])
def delete_citizen_draft(
    draft_id: str,
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    draft = (
        db.query(CitizenDraft)
        .filter(CitizenDraft.draft_id == draft_id, CitizenDraft.citizen_user_id == user.id)
        .first()
    )
    if not draft:
        raise HTTPException(status_code=404, detail="Draft not found.")
    db.delete(draft)
    db.commit()
    return {"deleted": True, "draft_id": draft_id}


@app.post("/api/grievances/drafts/guest", response_model=DraftItemResponse, tags=["Drafts"])
def save_guest_draft(req: DraftSaveRequest, db: Session = Depends(get_db)):
    """Save an unfinished draft for an unauthenticated citizen using a browser-scoped client_token."""
    token = (req.client_token or "").strip()
    if len(token) < 12:
        raise HTTPException(status_code=400, detail="A valid client_token (min 12 chars) is required for guest drafts.")
    draft = _upsert_draft(db, req, citizen_user_id=None, client_token=token)
    return _to_draft_item(draft)


@app.get("/api/grievances/drafts/guest/{client_token}", response_model=List[DraftItemResponse], tags=["Drafts"])
def list_guest_drafts(client_token: str, db: Session = Depends(get_db)):
    token = client_token.strip()
    if len(token) < 12:
        raise HTTPException(status_code=400, detail="Invalid client_token.")
    rows = (
        db.query(CitizenDraft)
        .filter(CitizenDraft.client_token == token, CitizenDraft.status == "SAVED")
        .order_by(CitizenDraft.last_saved_at.desc())
        .all()
    )
    return [_to_draft_item(d) for d in rows]


@app.delete("/api/grievances/drafts/guest/{client_token}/{draft_id}", tags=["Drafts"])
def delete_guest_draft(client_token: str, draft_id: str, db: Session = Depends(get_db)):
    draft = (
        db.query(CitizenDraft)
        .filter(CitizenDraft.draft_id == draft_id, CitizenDraft.client_token == client_token.strip())
        .first()
    )
    if not draft:
        raise HTTPException(status_code=404, detail="Guest draft not found.")
    db.delete(draft)
    db.commit()
    return {"deleted": True, "draft_id": draft_id}


@app.get("/api/grievances/similar", tags=["Grievances"])
def similar_grievance_counts(
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    """Return count of other grievances sharing the same incident cluster for each of the citizen's tickets."""
    my_tickets = (
        db.query(GrievanceTicket.grievance_id, GrievanceTicket.incident_cluster_id)
        .filter(GrievanceTicket.citizen_user_id == user.id)
        .all()
    )
    cluster_ids = sorted({cid for _, cid in my_tickets if cid})
    if not cluster_ids:
        return {}
    rows = (
        db.query(GrievanceTicket.incident_cluster_id, func.count(GrievanceTicket.grievance_id))
        .filter(GrievanceTicket.incident_cluster_id.in_(cluster_ids))
        .group_by(GrievanceTicket.incident_cluster_id)
        .all()
    )
    counts = {cid: int(cnt) for cid, cnt in rows}
    result: Dict[str, int] = {}
    for gid, cid in my_tickets:
        if cid and counts.get(cid, 0) > 1:
            result[gid] = counts[cid] - 1
    return result


@app.delete("/api/grievances/{grievance_id}", tags=["Grievances"])
def delete_citizen_grievance(
    grievance_id: str,
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    """Allow a citizen to delete their own open/waiting grievance and clean up linked records & objects."""
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket or ticket.citizen_user_id != user.id:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    if ticket.status in ("RESOLVED", "AUTO_RESOLVED", "CLOSED"):
        raise HTTPException(status_code=409, detail="Resolved or closed grievances cannot be deleted.")

    # Collect object keys before deleting DB rows
    atts = db.query(Attachment).filter(Attachment.grievance_id == grievance_id).all()
    obj_keys = [k for a in atts for k in (a.object_key, a.preview_object_key) if k]

    # Clean up linked child records cleanly
    ev_ids = [r[0] for r in db.query(EvidenceSubmission.evidence_id).filter(EvidenceSubmission.grievance_id == grievance_id).all()]
    if ev_ids:
        db.query(EvidenceReviewHistory).filter(EvidenceReviewHistory.evidence_id.in_(ev_ids)).delete(synchronize_session=False)
    db.query(EvidenceSubmission).filter(EvidenceSubmission.grievance_id == grievance_id).delete(synchronize_session=False)
    db.query(Attachment).filter(Attachment.grievance_id == grievance_id).delete(synchronize_session=False)

    t_ids = [r[0] for r in db.query(DepartmentTask.task_id).filter(DepartmentTask.grievance_id == grievance_id).all()]
    if t_ids:
        db.query(TaskDependency).filter((TaskDependency.task_id.in_(t_ids)) | (TaskDependency.depends_on_task_id.in_(t_ids))).delete(synchronize_session=False)
        db.query(TaskStatusHistory).filter(TaskStatusHistory.task_id.in_(t_ids)).delete(synchronize_session=False)
        db.query(TaskTransferHistory).filter(TaskTransferHistory.task_id.in_(t_ids)).delete(synchronize_session=False)
        db.query(TaskEscalation).filter(TaskEscalation.task_id.in_(t_ids)).delete(synchronize_session=False)
    db.query(DepartmentTask).filter(DepartmentTask.grievance_id == grievance_id).delete(synchronize_session=False)

    db.query(FollowUpMessage).filter(FollowUpMessage.grievance_id == grievance_id).delete(synchronize_session=False)
    db.query(AuditLog).filter(AuditLog.grievance_id == grievance_id).delete(synchronize_session=False)
    db.query(WebhookLog).filter(WebhookLog.grievance_id == grievance_id).delete(synchronize_session=False)
    db.query(PolicyImpactLog).filter(PolicyImpactLog.grievance_id == grievance_id).delete(synchronize_session=False)
    db.query(CitizenDraft).filter(CitizenDraft.submitted_grievance_id == grievance_id).update(
        {"submitted_grievance_id": None}, synchronize_session=False
    )
    db.delete(ticket)
    db.commit()

    for key in obj_keys:
        delete_private_object(key)

    return {"deleted": True, "grievance_id": grievance_id}


@app.get("/api/grievances/{grievance_id}", tags=["Grievances"])
def get_grievance_detail(
    grievance_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        if not IS_SQLITE:
            from app.extensions.v1_bridge import hf_get_case_snapshot

            snap = hf_get_case_snapshot(db, grievance_id)
            if snap:
                eff = _effective_role(user.role)
                if eff not in _STAFF_ROLES and str(snap["citizen"]) != str(user.id):
                    raise HTTPException(status_code=403, detail="You do not have access to this grievance.")
                if eff in ("DUTY_OFFICER", "SUPERVISOR") and (
                    (user.taluka and user.taluka.lower() != (snap["taluka"] or "").lower())
                    or (user.department_id and user.department_id != snap["dept"])
                ):
                    raise HTTPException(status_code=404, detail="Grievance not found.")
                return {
                    "grievance_id": snap["id"],
                    "citizen_name": "Protected Citizen" if snap["protected"] else (snap["legacy_citizen_name"] or "Citizen"),
                    "citizen_contact": "HIDDEN (Protected Identity)" if snap["protected"] else "On file",
                    "summary": (snap["report"] or "")[:160],
                    "masked_text": mask_pii(snap["report"] or ""),
                    "category_id": snap["cat"],
                    "department": snap["dept"],
                    "taluka": snap["taluka"],
                    "locality": snap["locality"],
                    "priority": "HIGH" if snap["review"] else "MEDIUM",
                    "status": snap["state"],
                    "policy_version": f"V{snap['v']}",
                    "source_origin": snap["source_origin"],
                    "missing_fields": list(snap["missing"] or []),
                    "sla_deadline": format_iso(snap["deadline"] or snap["due"]),
                    "created_at": format_iso(snap["submitted"]),
                    "audit_logs": [
                        {
                            "id": e["seq"],
                            "action_type": e["kind"],
                            "actor": "HF_ENGINE",
                            "model": f"policy-v{e['v']}",
                            "confidence": 1.0,
                            "timestamp": e["at"],
                            "reasoning": f"dept={e['dept']}, lvl={e['lvl']}, rev={e['rev']}",
                        }
                        for e in snap["events"]
                    ],
                }
        raise HTTPException(status_code=404, detail="Grievance not found.")
    eff_role = _effective_role(user.role)
    is_staff_or_admin = eff_role in _STAFF_ROLES or eff_role == "POLICY_ADMIN"
    if eff_role == "POLICY_ADMIN":
        # Policy Admin has read-only access to grievance metadata/override history (not private attachment bytes).
        pass
    elif eff_role in _STAFF_ROLES:
        if not _ticket_in_staff_scope(user, ticket, db=db):
            raise HTTPException(status_code=403, detail="You do not have access to this grievance.")
    elif ticket.citizen_user_id != user.id:
        raise HTTPException(status_code=403, detail="You do not have access to this grievance.")

    logs = (
        db.query(AuditLog)
        .filter(AuditLog.grievance_id == grievance_id)
        .order_by(AuditLog.id.asc())
        .all()
    )
    follow_ups = (
        db.query(FollowUpMessage)
        .filter(FollowUpMessage.grievance_id == grievance_id)
        .order_by(FollowUpMessage.id.asc())
        .all()
    )
    reminders = (
        db.query(ReminderLog)
        .filter(ReminderLog.grievance_id == grievance_id)
        .order_by(ReminderLog.id.asc())
        .all()
    )
    escalations = (
        db.query(EscalationEvent)
        .filter(EscalationEvent.grievance_id == grievance_id)
        .order_by(EscalationEvent.id.asc())
        .all()
    )
    cluster_size = 1
    if ticket.incident_cluster_id:
        cluster_size = (
            db.query(func.count(GrievanceTicket.grievance_id))
            .filter(GrievanceTicket.incident_cluster_id == ticket.incident_cluster_id)
            .scalar()
            or 1
        )
    missing_list = list(ticket.missing_fields_json or [])
    field_specs: Dict[str, Any] = {}
    _, _, active_tables = _get_active_policy_tables(db)
    override_specs = dict(ticket.override_field_specs_json or {})
    if active_tables is not None and missing_list:
        for fk in missing_list:
            if fk in active_tables[1]:
                field_specs[fk] = active_tables[1][fk]
    for fk in missing_list:
        if fk in override_specs and fk not in field_specs:
            field_specs[fk] = override_specs[fk]
    override_hist_rows = (
        db.query(GrievanceOverrideHistory)
        .filter(GrievanceOverrideHistory.grievance_id == grievance_id)
        .order_by(GrievanceOverrideHistory.created_at.desc(), GrievanceOverrideHistory.id.desc())
        .limit(50)
        .all()
    )

    dept_task_rows = (
        db.query(DepartmentTask)
        .filter(DepartmentTask.grievance_id == ticket.grievance_id)
        .order_by(DepartmentTask.created_at.asc(), DepartmentTask.task_id.asc())
        .all()
    )
    linked_task_rows = dept_task_rows
    task_progress = compute_grievance_task_progress(db, ticket.grievance_id)
    incomplete_mandatory = [t.task_id for t in dept_task_rows if t.is_mandatory and not is_task_verified_complete(t)]
    serialized_dept_tasks = [
        serialize_task(db, t) if is_staff_or_admin else serialize_citizen_task(db, t)
        for t in dept_task_rows
    ]

    return {
        "grievance_id": ticket.grievance_id,
        "linked_tasks": [serialize_task(db, lt) for lt in linked_task_rows],
        "is_multi_department": task_progress["is_multi_department"],
        "total_mandatory_tasks": task_progress["total_mandatory_tasks"],
        "completed_mandatory_tasks": task_progress["completed_mandatory_tasks"],
        "progress_percent": task_progress["progress_percent"],
        "eligible_for_closure": task_progress["eligible_for_closure"],
        "any_needs_review": task_progress["any_needs_review"],
        "citizen_name": "Protected Citizen" if str(ticket.citizen_contact or "").startswith("HIDDEN:") else ticket.citizen_name,
        "citizen_contact": _redact_contact_for_response(ticket.citizen_contact),
        "summary": ticket.ai_summary or "",
        "masked_text": ticket.masked_text or "",
        "original_complaint_text": mask_pii(ticket.original_complaint_text) if ticket.original_complaint_text else None,
        "original_language": ticket.original_language or ticket.language or "English",
        "translated_complaint_text": ticket.translated_complaint_text,
        "translation_status": ticket.translation_status or "NOT_NEEDED",
        "translation_provider": ticket.translation_provider or "none",
        "category_id": ticket.category_id,
        "department_id": ticket.department_id or "",
        "department": ticket.department,
        "assigned_to_user_id": ticket.assigned_to_user_id if is_staff_or_admin else None,
        "assigned_officer": ticket.assigned_officer if is_staff_or_admin else None,
        "assigned_role": ticket.assigned_role,
        "assigned_at": format_iso(ticket.assigned_at),
        "has_conflict": bool(ticket.has_conflict) if is_staff_or_admin else False,
        "conflict_reason": ticket.conflict_reason if is_staff_or_admin else None,
        "evidence_attempt_count": int(ticket.evidence_attempt_count or 0),
        "max_evidence_attempts": int(ticket.max_evidence_attempts or 5),
        "evidence_locked_for_user_id": ticket.evidence_locked_for_user_id if is_staff_or_admin else None,
        "blocked_duty_officer_ids": get_blocked_duty_officer_ids(ticket) if is_staff_or_admin else [],
        "ai_suggested_department": ticket.ai_suggested_department,
        "ai_suggested_department_id": ticket.ai_suggested_department_id,
        "ai_confidence": ticket.ai_confidence,
        "supervisor_queue_category": ticket.supervisor_queue_category,
        "routing_source": ticket.routing_source,
        "pending_assignment": bool(ticket.pending_assignment),
        "remaining_hours": _remaining_hours(ticket.sla_deadline),
        "assignment_history": [
            {
                "id": ah.id,
                "task_id": ah.task_id,
                "event_type": ah.event_type,
                "from_department_id": ah.from_department_id,
                "to_department_id": ah.to_department_id,
                "from_user_id": ah.from_user_id,
                "to_user_id": ah.to_user_id,
                "from_label": ah.from_label,
                "to_label": ah.to_label,
                "actor_role": ah.actor_role,
                "actor_label": ah.actor_label,
                "reason": ah.reason,
                "ai_suggested_department_id": ah.ai_suggested_department_id,
                "ai_confidence": ah.ai_confidence,
                "created_at": format_iso(ah.created_at) or "",
            }
            for ah in (
                db.query(AssignmentHistory)
                .filter(AssignmentHistory.grievance_id == ticket.grievance_id)
                .order_by(AssignmentHistory.created_at.desc(), AssignmentHistory.id.desc())
                .limit(100)
                .all()
            )
        ],
        "taluka": ticket.taluka,
        "locality": ticket.locality or "Unspecified",
        "priority": ticket.priority,
        "status": ticket.status,
        "policy_version": ticket.policy_version or "V1",
        "missing_fields": missing_list,
        "missing_field_specs": field_specs,
        "answers": dict(ticket.answers_json or {}),
        "rev": int(ticket.rev or 1),
        "repair_cycle": int(ticket.repair_cycle or 1),
        "escalation_level": int(ticket.escalation_level or 0),
        "escalation_owner_role": ticket.escalation_owner_role or "DUTY_OFFICER",
        "human_intervention_required": (
            (ticket.escalation_owner_role == "HUMAN_INTERVENTION")
            or int(ticket.escalation_level or 0) >= 3
        ),
        "prior_sla_deadline": format_iso(ticket.prior_sla_deadline),
        "individual_override_active": bool(ticket.individual_override_active),
        "override_sla_days": ticket.override_sla_days,
        "override_deadline": format_iso(ticket.override_deadline),
        "override_history": [
            {
                "id": oh.id,
                "scope": oh.scope,
                "admin_email": oh.admin_email,
                "previous_values": dict(oh.previous_values_json or {}),
                "updated_values": dict(oh.updated_values_json or {}),
                "reason": oh.reason,
                "created_at": format_iso(oh.created_at) or "",
            }
            for oh in override_hist_rows
        ],
        "suggested_sop": ticket.suggested_sop or "",
        "policy_gate_reason": ticket.policy_gate_reason,
        "duplicate_cluster_id": ticket.incident_cluster_id,
        "cluster_size": cluster_size,
        "sla_deadline": format_iso(ticket.sla_deadline),
        "sla_breach_risk": bool(ticket.sla_breach_risk),
        "resolution_notes": ticket.resolution_notes or "",
        "rag_indexed": bool(ticket.rag_indexed),
        "awaiting_citizen_reply": bool(ticket.awaiting_citizen_reply),
        "citizen_reply_requested_at": format_iso(ticket.citizen_reply_requested_at),
        "last_citizen_response_at": format_iso(ticket.last_citizen_response_at),
        "last_reminder_at": format_iso(ticket.last_reminder_at),
        "reminder_count": int(ticket.reminder_count or 0),
        "needs_human_attention": bool(ticket.needs_human_attention),
        "escalation_reason": ticket.escalation_reason,
        "last_synced_at": format_iso(ticket.last_synced_at or ticket.created_at),
        "created_at": format_iso(ticket.created_at),
        "updated_at": format_iso(ticket.updated_at),
        "department_tasks": serialized_dept_tasks,
        "mandatory_tasks_remaining": incomplete_mandatory,
        "grievance_eligible_for_closure": len(incomplete_mandatory) == 0,
        "follow_ups": [
            {
                "id": f.id,
                "sender_role": f.sender_role,
                "message_type": f.message_type,
                "message_text": f.message_text,
                "requires_response": bool(f.requires_response),
                "created_at": format_iso(f.created_at),
            }
            for f in follow_ups
        ],
        "reminders": [
            {
                "id": r.id,
                "reminder_number": r.reminder_number,
                "channel": r.channel,
                "status": r.status,
                "interval_hours": r.interval_hours,
                "message": r.message,
                "sent_at": format_iso(r.sent_at),
            }
            for r in reminders
        ],
        "escalations": [
            {
                "id": e.id,
                "reason_code": e.reason_code,
                "reason_detail": e.reason_detail,
                "priority_at_trigger": e.priority_at_trigger,
                "escalated_by": e.escalated_by,
                "created_at": format_iso(e.created_at),
            }
            for e in escalations
        ],
        "audit_logs": [
            {
                "id": l.id,
                "action_type": l.action_type,
                "actor": l.actor,
                "model": l.model,
                "confidence": l.confidence,
                "timestamp": l.timestamp,
                "reasoning": l.reasoning,
            }
            for l in logs
        ],
    }


@app.patch("/api/grievances/{grievance_id}/answers", tags=["Grievances"])
def submit_missing_policy_answers(
    grievance_id: str,
    req: CitizenAnswersRequest,
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    """Allow citizen owner to supply only the currently missing dynamic policy fields."""
    from app.extensions import policy as policy_mod

    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    if ticket.citizen_user_id != user.id:
        raise HTTPException(status_code=403, detail="You can only update answers for your own grievances.")
    if ticket.status in ("RESOLVED", "CLOSED", "AUTO_RESOLVED"):
        raise HTTPException(status_code=409, detail="Cannot answer fields on a resolved or closed grievance.")

    vid, _, tables = _get_active_policy_tables(db)
    override_specs = dict(ticket.override_field_specs_json or {})
    if (tables is None or ticket.category_id not in tables[2]) and not override_specs:
        raise HTTPException(status_code=409, detail="Active policy schema does not define dynamic fields for this category.")

    missing = set(ticket.missing_fields_json or [])
    if not missing:
        raise HTTPException(status_code=409, detail="No missing policy fields remain for this grievance.")
    bad_keys = sorted(k for k in req.answers if k not in missing)
    if bad_keys:
        raise HTTPException(
            status_code=422,
            detail=f"Only requested missing fields may be answered ({', '.join(bad_keys)} not requested).",
        )

    field_defs: Dict[str, Any] = dict(tables[1]) if tables is not None else {}
    field_defs.update(override_specs)
    for fk, val in req.answers.items():
        if fk not in field_defs:
            raise HTTPException(status_code=422, detail=f"Unknown policy field: {fk}")
        if not policy_mod.valid(field_defs[fk], val):
            raise HTTPException(
                status_code=422,
                detail=f"Invalid value for field '{fk}' (expected {field_defs[fk]['kind']}).",
            )

    merged_answers = dict(ticket.answers_json or {})
    merged_answers.update(req.answers)
    submitted_at = _utc_aware(ticket.created_at) or datetime.now(timezone.utc)
    policy_missing: List[str] = []
    if tables is not None and ticket.category_id in tables[2]:
        ev = policy_mod.evaluate(tables, ticket.category_id, ticket.taluka or "Nanded", submitted_at, merged_answers)
        policy_missing = list(ev["missing"])
    else:
        ev = {"missing": []}
    for ok_k in override_specs:
        if ok_k not in merged_answers or merged_answers[ok_k] in (None, ""):
            if ok_k not in policy_missing:
                policy_missing.append(ok_k)
    ev["missing"] = policy_missing

    now = utcnow()
    ticket.answers_json = merged_answers
    ticket.missing_fields_json = list(ev["missing"])
    ticket.rev = int(ticket.rev or 1) + 1
    ticket.updated_at = now
    db.commit()
    db.refresh(ticket)

    log_ai_action(
        db=db,
        grievance_id=grievance_id,
        action_type="ANSWERS_UPDATED",
        confidence=1.0,
        reasoning=f"Citizen supplied {len(req.answers)} policy field answer(s) for {vid or ticket.policy_version}; remaining missing={ev['missing']}.",
        actor="CITIZEN_PORTAL",
    )
    dept_task_rows = (
        db.query(DepartmentTask)
        .filter(DepartmentTask.grievance_id == ticket.grievance_id)
        .order_by(DepartmentTask.created_at.asc(), DepartmentTask.task_id.asc())
        .all()
    )
    linked_task_rows = dept_task_rows
    incomplete_mandatory = [t.task_id for t in dept_task_rows if t.is_mandatory and not is_task_verified_complete(t)]
    serialized_dept_tasks = [
        serialize_task(db, t) if _effective_role(user.role) in _STAFF_ROLES else serialize_citizen_task(db, t)
        for t in dept_task_rows
    ]

    return {
        "grievance_id": ticket.grievance_id,
        "linked_tasks": [serialize_task(db, lt) for lt in linked_task_rows],
        "department_tasks": serialized_dept_tasks,
        "mandatory_tasks_remaining": incomplete_mandatory,
        "grievance_eligible_for_closure": len(incomplete_mandatory) == 0,
        "policy_version": ticket.policy_version or vid or "V1",
        "missing_fields": list(ticket.missing_fields_json or []),
        "answers": dict(ticket.answers_json or {}),
        "rev": int(ticket.rev or 1),
        "sla_deadline": format_iso(ticket.sla_deadline),
        "created_at": format_iso(ticket.created_at),
    }


@app.post("/api/grievances/{grievance_id}/dispute", tags=["Grievances"])
def dispute_grievance(
    grievance_id: str,
    req: DisputeRequest,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    if _effective_role(user.role) not in _STAFF_ROLES and ticket.citizen_user_id != user.id:
        raise HTTPException(status_code=403, detail="You do not have access to dispute this grievance.")
    if req.rev is not None and int(req.rev) != int(ticket.rev or 1):
        raise HTTPException(status_code=409, detail="Stale case revision.")
    if ticket.status == "HUMAN_REVIEW" and str(ticket.policy_gate_reason or "").startswith("Disputed:"):
        raise HTTPException(status_code=409, detail="Complaint has already been reopened and is awaiting human review.")

    now = utcnow()
    safe_reason = mask_pii(req.reason)
    new_cycle = int(ticket.repair_cycle or 1) + 1
    ticket.repair_cycle = new_cycle
    ticket.status = "HUMAN_REVIEW"
    ticket.resolved_at = None

    actor_label = "HUMAN_OFFICER" if _effective_role(user.role) in _STAFF_ROLES else "CITIZEN_PORTAL"
    advance_sla_escalation_ladder(
        db=db,
        ticket=ticket,
        now_dt=now,
        reason_prefix="DISPUTE_REOPEN",
        detail_override=f"Ticket reopened on same ID (cycle {new_cycle}): {safe_reason}",
        escalated_by=actor_label,
        deadline_base=now,
    )
    ticket.policy_gate_reason = f"Disputed: {safe_reason}"
    ticket.updated_at = now
    flag_ticket_conflict(
        db=db,
        ticket=ticket,
        reason=f"Citizen disputed resolution: {safe_reason}",
        actor=actor_label,
        route_to_supervisor=True,
        now=now,
    )
    db.commit()
    db.refresh(ticket)

    log_ai_action(
        db=db,
        grievance_id=grievance_id,
        action_type="TICKET_DISPUTED",
        confidence=1.0,
        reasoning=f"Ticket reopened to HUMAN_REVIEW (level {ticket.escalation_level}: {ticket.escalation_owner_role}, prior_deadline={format_iso(ticket.prior_sla_deadline)}). Reason: {safe_reason}",
        actor=actor_label,
    )
    adv_disp = detect_adversarial_intent(req.reason)
    if adv_disp["detected"]:
        record_security_event(
            db=db,
            event_type="PROMPT_INJECTION_DETECTED",
            blocked_action="DISPUTE_UNTRUSTED_INSTRUCTIONS_IGNORED",
            reason=f"Dispute text contained untrusted instructions: {', '.join(adv_disp['categories'])}.",
            actor_user_id=user.id,
            actor_role=user.role,
            grievance_id=grievance_id,
            categories=adv_disp["categories"],
            severity=adv_disp["severity"],
            outcome="IGNORED_UNTRUSTED_INSTRUCTIONS",
        )
    background_tasks.add_task(_bg_dispatch_webhook, grievance_id, ticket.department_id or "", "TICKET_DISPUTED")

    return {
        "grievance_id": grievance_id,
        "status": ticket.status,
        "repair_cycle": int(ticket.repair_cycle or 1),
        "escalation_level": int(ticket.escalation_level or 0),
        "escalation_owner_role": ticket.escalation_owner_role,
        "prior_sla_deadline": format_iso(ticket.prior_sla_deadline),
        "sla_deadline": format_iso(ticket.sla_deadline),
        "rev": int(ticket.rev or 1),
        "message": "Dispute recorded and ticket reopened for human review.",
    }


# --- Drafts, Private Issue Images, Evidence Linking & Manual Review (NO visual AI) ---

def _to_attachment_meta(att: Attachment) -> AttachmentMetadataResponse:
    # NEVER expose restricted_lat, restricted_lon, restricted_accuracy_m, object_key, or raw EXIF!
    return AttachmentMetadataResponse(
        attachment_id=att.attachment_id,
        purpose=att.purpose,
        scan_status=att.scan_status,
        validated_mime=att.validated_mime,
        width=att.width,
        height=att.height,
        byte_size=att.byte_size,
        repair_cycle=att.repair_cycle,
        location_reference=att.location_reference,
        landmark_confirmed=bool(att.landmark_confirmed),
        preview_available=(att.scan_status == "CLEAN" and bool(att.preview_object_key)),
        uploaded_at=format_iso(att.uploaded_at) or "",
    )


def _to_evidence_response(
    ev: EvidenceSubmission,
    ticket: Optional[GrievanceTicket] = None,
    *,
    escalated_to_supervisor: bool = False,
) -> EvidenceResponse:
    findings = list(ev.ai_findings or [])
    verdict = None
    diff_score = None
    for f in findings:
        code = f.get("code")
        if code == "VERDICT" and verdict is None:
            verdict = str(f.get("detail") or "") or None
        elif code == "DIFFERENCE_SCORE" and diff_score is None:
            try:
                diff_score = float(f.get("detail"))
            except (TypeError, ValueError):
                pass
    attempt_count = int(getattr(ticket, "evidence_attempt_count", 0) or 0) if ticket is not None else 0
    max_attempts = int(getattr(ticket, "max_evidence_attempts", 5) or 5) if ticket is not None else 5
    locked_uid = getattr(ticket, "evidence_locked_for_user_id", None) if ticket is not None else None
    remaining = max(0, max_attempts - attempt_count)
    return EvidenceResponse(
        evidence_id=ev.evidence_id,
        grievance_id=ev.grievance_id,
        task_id=ev.task_id,
        repair_cycle=ev.repair_cycle,
        evidence_mode=ev.evidence_mode,
        baseline_attachment_id=ev.baseline_attachment_id,
        after_attachment_id=ev.after_attachment_id,
        work_note=ev.work_note or "",
        landmark_confirmed=bool(ev.landmark_confirmed),
        uncertainty_flags=list(ev.uncertainty_flags or []),
        review_decision=ev.review_decision,
        reviewer_user_id=ev.reviewer_user_id,
        review_reason=ev.review_reason,
        reviewed_at=format_iso(ev.reviewed_at),
        ai_assessment_status=ev.ai_assessment_status or "NOT_RUN",
        ai_evidence_ids=list(ev.ai_evidence_ids or []),
        ai_uncertainty=ev.ai_uncertainty,
        ai_model_version=ev.ai_model_version,
        ai_findings=findings,
        verdict=verdict,
        difference_score=diff_score,
        attempt_count=attempt_count,
        max_attempts=max_attempts,
        remaining_attempts=remaining,
        locked_for_user_id=locked_uid,
        escalated_to_supervisor=escalated_to_supervisor,
        created_at=format_iso(ev.created_at) or "",
    )


def _read_bounded_upload(upload: UploadFile, max_bytes: int = MAX_IMAGE_BYTES) -> bytes:
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = upload.file.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="Image exceeds 5 MiB limit.")
        chunks.append(chunk)
    return b"".join(chunks)


def _can_view_attachment(user: User, att: Attachment, db: Session) -> bool:
    eff = _effective_role(user.role)
    if eff == "CITIZEN":
        if att.draft_id:
            d = db.query(CitizenDraft).filter(CitizenDraft.draft_id == att.draft_id).first()
            return bool(d and d.citizen_user_id == user.id)
        if att.grievance_id:
            t = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == att.grievance_id).first()
            return bool(t and t.citizen_user_id == user.id)
        return False
    if eff in _STAFF_ROLES:
        if att.grievance_id:
            t = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == att.grievance_id).first()
            return bool(t and _ticket_in_staff_scope(user, t))
        return False  # Citizens' unsubmitted drafts are never visible to staff.
    return False  # POLICY_ADMIN cannot view complaint contents or images.


@app.post(
    "/api/grievances/drafts/{draft_id}/images",
    response_model=AttachmentAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["Drafts & Media"],
)
def upload_draft_image(
    draft_id: str,
    file: UploadFile = File(...),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    _check_rate_limit(db, f"img-upload:user:{user.id}", 20)
    draft = db.query(CitizenDraft).filter(CitizenDraft.draft_id == draft_id).first()
    if not draft or draft.citizen_user_id != user.id:
        raise HTTPException(status_code=404, detail="Draft not found.")
    if draft.status != "SAVED":
        raise HTTPException(status_code=409, detail="Draft is no longer editable.")

    idem = (idempotency_key or "").strip()
    if not idem:
        raise HTTPException(status_code=422, detail="Idempotency-Key header required.")
    prev = db.query(Attachment).filter(Attachment.idempotency_key == idem).first()
    if prev:
        if prev.draft_id != draft_id or prev.uploader_user_id != user.id:
            raise HTTPException(status_code=409, detail="Idempotency key conflict.")
        return AttachmentAcceptedResponse(
            attachment_id=prev.attachment_id,
            purpose=prev.purpose,
            scan_status=prev.scan_status,
            validated_mime=prev.validated_mime,
            byte_size=prev.byte_size,
        )

    issue_count = db.query(func.count(Attachment.attachment_id)).filter(Attachment.draft_id == draft_id, Attachment.purpose == "ISSUE").scalar() or 0
    if issue_count >= MAX_ISSUE_IMAGES_PER_CASE:
        raise HTTPException(status_code=429, detail="Maximum 5 issue images per draft/case.", headers={"Retry-After": "60"})

    try:
        validate_upload_extension(file.filename)
        raw = _read_bounded_upload(file)
        meta = validate_and_inspect_image(raw)
    except MediaValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))

    # Store strictly in private quarantine; ZERO AI calls; unscanned files remain inaccessible.
    try:
        obj_key = store_private_object(
            raw,
            meta["format"],
            subdir="quarantine",
            content_type=meta["mime_type"],
        )
    except StorageError as exc:
        raise HTTPException(status_code=503, detail=f"Storage unavailable: {exc}")

    att_id = f"ATT-{uuid.uuid4().hex[:20]}"
    att = Attachment(
        attachment_id=att_id,
        idempotency_key=idem,
        draft_id=draft_id,
        grievance_id=None,
        uploader_user_id=user.id,
        uploader_role="CITIZEN",
        purpose="ISSUE",  # Server-assigned!
        object_key=obj_key,
        preview_object_key=None,
        validated_mime=meta["mime_type"],
        width=meta["width"],
        height=meta["height"],
        byte_size=meta["byte_size"],
        sha256=meta["sha256"],
        scan_status="QUARANTINED",
        repair_cycle=1,
    )
    db.add(att)
    try:
        db.commit()
    except Exception:
        db.rollback()
        delete_private_object(obj_key)
        raise HTTPException(status_code=503, detail="Failed to record attachment metadata; upload rolled back.")
    return AttachmentAcceptedResponse(
        attachment_id=att.attachment_id,
        purpose=att.purpose,
        scan_status=att.scan_status,
        validated_mime=att.validated_mime,
        byte_size=att.byte_size,
    )


@app.post(
    "/api/grievances/{grievance_id}/images",
    response_model=AttachmentAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["Drafts & Media"],
)
def upload_case_image(
    grievance_id: str,
    file: UploadFile = File(...),
    purpose: str = Form(default="ISSUE"),
    rev: int = Form(...),
    task_id: Optional[str] = Form(default=None),
    location_reference: Optional[str] = Form(default=None),
    landmark_confirmed: bool = Form(default=False),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _check_rate_limit(db, f"img-upload:user:{user.id}", 20)
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")

    eff_role = _effective_role(user.role)
    purpose_up = (purpose or "").strip().upper()
    if eff_role == "CITIZEN":
        if ticket.citizen_user_id != user.id:
            raise HTTPException(status_code=404, detail="Grievance not found.")
        if purpose_up != "ISSUE":
            raise HTTPException(status_code=403, detail="Citizens may only upload ISSUE images.")
    elif eff_role in _STAFF_ROLES:
        if not _ticket_in_staff_scope(user, ticket, db=db):
            raise HTTPException(status_code=404, detail="Grievance not found.")
        if purpose_up not in ("BEFORE", "AFTER"):
            raise HTTPException(status_code=422, detail="Officers must specify purpose BEFORE or AFTER.")
    else:
        raise HTTPException(status_code=403, detail="Role not permitted to upload case images.")

    if ticket.status in ("RESOLVED", "CLOSED", "AUTO_RESOLVED"):
        raise HTTPException(status_code=409, detail="Cannot upload images to a resolved or closed case.")
    if int(ticket.rev or 1) != int(rev):
        raise HTTPException(status_code=409, detail="Stale case revision.")

    idem = (idempotency_key or "").strip()
    prev = db.query(Attachment).filter(Attachment.idempotency_key == idem).first()
    if prev:
        if prev.grievance_id != grievance_id or prev.uploader_user_id != user.id:
            raise HTTPException(status_code=409, detail="Idempotency key conflict.")
        return AttachmentAcceptedResponse(
            attachment_id=prev.attachment_id,
            purpose=prev.purpose,
            scan_status=prev.scan_status,
            validated_mime=prev.validated_mime,
            byte_size=prev.byte_size,
        )

    if purpose_up == "ISSUE":
        issue_count = db.query(func.count(Attachment.attachment_id)).filter(Attachment.grievance_id == grievance_id, Attachment.purpose == "ISSUE").scalar() or 0
        if issue_count >= MAX_ISSUE_IMAGES_PER_CASE:
            raise HTTPException(status_code=429, detail="Maximum 5 issue images per case.", headers={"Retry-After": "60"})

    try:
        validate_upload_extension(file.filename)
        raw = _read_bounded_upload(file)
        meta = validate_and_inspect_image(raw)
    except MediaValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))

    # NOTE: Photo upload alone NEVER changes ticket.status to RESOLVED.
    try:
        obj_key = store_private_object(
            raw,
            meta["format"],
            subdir="quarantine",
            content_type=meta["mime_type"],
        )
    except StorageError as exc:
        raise HTTPException(status_code=503, detail=f"Storage unavailable: {exc}")

    att = Attachment(
        attachment_id=f"ATT-{uuid.uuid4().hex[:20]}",
        idempotency_key=idem,
        draft_id=None,
        grievance_id=grievance_id,
        task_id=(task_id or "").strip() or None,
        uploader_user_id=user.id,
        uploader_role=eff_role,
        purpose=purpose_up,
        object_key=obj_key,
        preview_object_key=None,
        validated_mime=meta["mime_type"],
        width=meta["width"],
        height=meta["height"],
        byte_size=meta["byte_size"],
        sha256=meta["sha256"],
        scan_status="QUARANTINED",
        location_reference=(location_reference or ticket.site_reference or ticket.locality or "Unspecified")[:120],
        landmark_confirmed=bool(landmark_confirmed),
        repair_cycle=int(ticket.repair_cycle or 1),
    )
    db.add(att)
    try:
        db.commit()
    except Exception:
        db.rollback()
        delete_private_object(obj_key)
        raise HTTPException(status_code=503, detail="Failed to record attachment metadata; upload rolled back.")
    log_ai_action(
        db=db,
        grievance_id=grievance_id,
        action_type="ATTACHMENT_UPLOADED",
        confidence=1.0,
        reasoning=f"Uploaded {att.purpose} photograph {att.attachment_id} ({att.width}x{att.height}, {att.validated_mime}); quarantined pending scan. Photo upload alone does not resolve the grievance.",
        actor="CITIZEN_PORTAL" if eff_role == "CITIZEN" else "HUMAN_OFFICER",
    )
    return AttachmentAcceptedResponse(
        attachment_id=att.attachment_id,
        purpose=att.purpose,
        scan_status=att.scan_status,
        validated_mime=att.validated_mime,
        byte_size=att.byte_size,
    )


@app.get("/api/attachments/{attachment_id}", response_model=AttachmentMetadataResponse, tags=["Drafts & Media"])
def get_attachment_metadata(
    attachment_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    att = db.query(Attachment).filter(Attachment.attachment_id == attachment_id).first()
    if not att or not _can_view_attachment(user, att, db):
        raise HTTPException(status_code=404, detail="Attachment not found.")
    return _to_attachment_meta(att)


@app.get("/api/attachments/{attachment_id}/content", tags=["Drafts & Media"])
def get_attachment_preview_content(
    attachment_id: str,
    redirect: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    att = db.query(Attachment).filter(Attachment.attachment_id == attachment_id).first()
    if not att or not _can_view_attachment(user, att, db):
        raise HTTPException(status_code=404, detail="Attachment not found.")
    if att.scan_status != "CLEAN" or not att.preview_object_key:
        raise HTTPException(status_code=409, detail="Attachment is quarantined or unavailable until scanned.")
    if redirect:
        try:
            url = presign_get_url(att.preview_object_key, expires_in=300)
        except StorageError as exc:
            raise HTTPException(status_code=503, detail=f"Storage unavailable: {exc}")
        if url:
            return RedirectResponse(url=url, status_code=307, headers={"Cache-Control": "no-store"})
    try:
        data = read_private_object(att.preview_object_key)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Preview object unavailable.")
    except StorageError as exc:
        raise HTTPException(status_code=503, detail=f"Storage unavailable: {exc}")
    return RawResponse(
        content=data,
        media_type=att.validated_mime,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@app.post("/api/attachments/{attachment_id}/scan", response_model=AttachmentMetadataResponse, tags=["Drafts & Media"])
def scan_attachment(
    attachment_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Run security scanning, EXIF hint extraction (pre-strip), and preview sanitization on a quarantined upload."""
    att = db.query(Attachment).filter(Attachment.attachment_id == attachment_id).first()
    if not att or not _can_view_attachment(user, att, db):
        raise HTTPException(status_code=404, detail="Attachment not found.")
    scan_and_sanitize_attachment(db, attachment_id)
    db.refresh(att)
    if att.grievance_id:
        has_time = att.captured_at is not None
        has_gps = att.restricted_lat is not None and att.restricted_lon is not None
        log_ai_action(
            db=db,
            grievance_id=att.grievance_id,
            action_type="ATTACHMENT_SCANNED",
            confidence=1.0,
            reasoning=f"Scanned {att.purpose} attachment {att.attachment_id}: status={att.scan_status}, exif_time={'present' if has_time else 'missing'}, exif_gps={'present' if has_gps else 'missing'}.",
            actor="SYSTEM_SCANNER",
        )
    return _to_attachment_meta(att)


@app.get("/api/grievances/{grievance_id}/evidence", tags=["Evidence & Review"])
def list_grievance_evidence(
    grievance_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return authorized attachments, evidence bundles, AI findings, and append-only review history."""
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    eff = _effective_role(user.role)
    if eff == "CITIZEN":
        if ticket.citizen_user_id != user.id:
            raise HTTPException(status_code=404, detail="Grievance not found.")
    elif eff in _STAFF_ROLES:
        if not _ticket_in_staff_scope(user, ticket, db=db):
            raise HTTPException(status_code=404, detail="Grievance not found.")
    else:
        raise HTTPException(status_code=403, detail="Role not permitted to view grievance evidence.")

    atts = (
        db.query(Attachment)
        .filter(Attachment.grievance_id == grievance_id)
        .order_by(Attachment.uploaded_at.asc())
        .all()
    )
    evs = (
        db.query(EvidenceSubmission)
        .filter(EvidenceSubmission.grievance_id == grievance_id)
        .order_by(EvidenceSubmission.created_at.desc())
        .all()
    )
    hist = (
        db.query(EvidenceReviewHistory)
        .filter(EvidenceReviewHistory.grievance_id == grievance_id)
        .order_by(EvidenceReviewHistory.created_at.asc())
        .all()
    )
    blocked_ids = get_blocked_duty_officer_ids(ticket)
    att_count = int(ticket.evidence_attempt_count or 0)
    max_att = int(ticket.max_evidence_attempts or 5)
    return {
        "grievance_id": grievance_id,
        "rev": int(ticket.rev or 1),
        "repair_cycle": int(ticket.repair_cycle or 1),
        "disclaimer": AI_DISCLAIMER,
        "evidence_attempt_count": att_count,
        "max_evidence_attempts": max_att,
        "remaining_attempts": max(0, max_att - att_count),
        "evidence_locked_for_user_id": ticket.evidence_locked_for_user_id,
        "blocked_duty_officer_ids": blocked_ids if eff in _STAFF_ROLES else [],
        "locked_for_current_user": (eff == "DUTY_OFFICER" and user.id in blocked_ids),
        "attachments": [
            {
                **_to_attachment_meta(a).model_dump(),
                "uploader_role": a.uploader_role,
                "uploader_user_id": a.uploader_user_id if eff in _STAFF_ROLES else None,
                "metadata_status": {
                    "has_capture_time": a.captured_at is not None,
                    "has_gps": a.restricted_lat is not None and a.restricted_lon is not None,
                    "timestamp_status": "EXIF_UNVERIFIED" if a.captured_at is not None else "MISSING",
                    "gps_status": "EXIF_UNVERIFIED" if (a.restricted_lat is not None and a.restricted_lon is not None) else "MISSING",
                    "missing_metadata_reasons": [
                        *(["Capture timestamp absent in uploaded file EXIF (never fabricated; treated as uncertain, not fraud)."] if a.captured_at is None else []),
                        *(["GPS coordinates absent in uploaded file EXIF (never fabricated; treated as uncertain, not fraud)."] if (a.restricted_lat is None or a.restricted_lon is None) else []),
                    ],
                    "note": "EXIF hints are unverified metadata, never definitive proof of location or time.",
                },
            }
            for a in atts
        ],
        "evidence_submissions": [_to_evidence_response(ev, ticket=ticket).model_dump() for ev in evs],
        "review_history": [
            {
                "id": h.id,
                "evidence_id": h.evidence_id,
                "reviewer_user_id": h.reviewer_user_id,
                "decision": h.decision,
                "reason": h.reason,
                "created_at": format_iso(h.created_at),
            }
            for h in hist
        ],
    }


@app.get("/api/officer/evidence/pending", tags=["Evidence & Review"])
def list_pending_evidence_reviews(
    user: User = Depends(require_reviewer),
    db: Session = Depends(get_db),
):
    """List pending and NEEDS_MORE_EVIDENCE submissions in reviewer's scope awaiting independent review."""
    evs = (
        db.query(EvidenceSubmission)
        .filter(EvidenceSubmission.review_decision.in_(["PENDING", "NEEDS_MORE_EVIDENCE"]))
        .order_by(EvidenceSubmission.created_at.desc())
        .all()
    )
    items = []
    for ev in evs:
        ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == ev.grievance_id).first()
        if not ticket or not _ticket_in_staff_scope(user, ticket):
            continue
        items.append({
            **_to_evidence_response(ev).model_dump(),
            "grievance_status": ticket.status,
            "priority": ticket.priority,
            "department": ticket.department,
            "taluka": ticket.taluka,
            "ai_summary": ticket.ai_summary,
            "self_review_blocked": ev.submitted_by_user_id == user.id,
        })
    return {"total": len(items), "disclaimer": AI_DISCLAIMER, "items": items}


@app.post("/api/officer/tickets/{grievance_id}/evidence", response_model=EvidenceResponse, status_code=status.HTTP_201_CREATED, tags=["Evidence & Review"])
def submit_ticket_evidence(
    grievance_id: str,
    req: EvidenceLinkRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket or not _ticket_in_staff_scope(user, ticket, db=db):
        raise HTTPException(status_code=404, detail="Grievance not found.")
    if ticket.status in ("RESOLVED", "CLOSED", "AUTO_RESOLVED"):
        raise HTTPException(status_code=409, detail="Case is already resolved or closed.")
    if int(ticket.rev or 1) != int(req.rev):
        raise HTTPException(status_code=409, detail="Stale case revision.")
    if _effective_role(user.role) == "DUTY_OFFICER" and user.id in get_blocked_duty_officer_ids(ticket):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Evidence upload locked for your account after exceeding the maximum failed E4 attempts. Escalated to your department supervisor.",
        )

    current_cycle = int(ticket.repair_cycle or 1)
    flags: List[str] = []
    evidence_ids: List[str] = []
    mode = "before_after" if (req.baseline_attachment_id or req.after_attachment_id) else "officer_note"
    verification: Optional[Dict[str, Any]] = None

    if mode == "officer_note":
        if not req.work_note.strip():
            raise HTTPException(status_code=422, detail="Work note is required when no photo pair is linked.")
    else:
        if not req.baseline_attachment_id or not req.after_attachment_id:
            raise HTTPException(status_code=422, detail="Both baseline and after attachment IDs are required.")
        if req.baseline_attachment_id == req.after_attachment_id:
            raise HTTPException(status_code=422, detail="Baseline and after attachments must be distinct.")

        base_att = db.query(Attachment).filter(Attachment.attachment_id == req.baseline_attachment_id).first()
        after_att = db.query(Attachment).filter(Attachment.attachment_id == req.after_attachment_id).first()
        if not base_att or not after_att:
            raise HTTPException(status_code=404, detail="One or more attachments not found.")
        if base_att.grievance_id != grievance_id or after_att.grievance_id != grievance_id:
            raise HTTPException(status_code=409, detail="Attachments must belong to the same grievance.")
        if base_att.scan_status != "CLEAN" or after_att.scan_status != "CLEAN":
            raise HTTPException(status_code=409, detail="Attachments must pass scanning before linking.")

        # Permit same-case citizen ISSUE as baseline (preserving original uploader), or officer BEFORE.
        if base_att.purpose == "ISSUE":
            if base_att.uploader_role != "CITIZEN":
                raise HTTPException(status_code=409, detail="Invalid ISSUE baseline uploader.")
        elif base_att.purpose == "BEFORE":
            if base_att.uploader_role not in _STAFF_ROLES:
                raise HTTPException(status_code=403, detail="Officer BEFORE image must originate from authorized staff.")
            if base_att.repair_cycle != current_cycle:
                raise HTTPException(status_code=409, detail="Baseline attachment belongs to a stale repair cycle.")
        else:
            raise HTTPException(status_code=422, detail="Baseline attachment must be ISSUE or BEFORE.")

        # AFTER must originate from the submitting officer for the current repair cycle.
        if after_att.purpose != "AFTER":
            raise HTTPException(status_code=422, detail="Repair proof must use an AFTER attachment.")
        if after_att.uploader_user_id != user.id:
            raise HTTPException(status_code=403, detail="AFTER image must originate from the assigned officer.")
        if after_att.repair_cycle != current_cycle:
            raise HTTPException(status_code=409, detail="AFTER attachment belongs to a stale repair cycle.")
        if req.task_id and (
            (after_att.task_id and after_att.task_id != req.task_id)
            or (base_att.purpose == "BEFORE" and base_att.task_id and base_att.task_id != req.task_id)
        ):
            raise HTTPException(status_code=409, detail="Attachment task mismatch.")
        # Run unified Extension 04 anti-spoofing + pixel/structural diff + optional Gemini Vision verification.
        # Note: identical SHA-256 baseline/after photos are now processed by verify_attachment_pair()
        # so they are recorded as SUSPICIOUS (IDENTICAL_BEFORE_AFTER) and increment the E4 attempt counter.
        verification = verify_attachment_pair(
            db=db,
            ticket=ticket,
            baseline_att=base_att,
            after_att=after_att,
            work_note=req.work_note.strip(),
            landmark_confirmed=bool(req.landmark_confirmed),
        )
        flags = verification["uncertainty_flags"]
        evidence_ids = [base_att.attachment_id, after_att.attachment_id]

    ai_status = verification["ai_assessment_status"] if verification else "NOT_RUN"
    ai_uncertainty = (
        verification["ai_uncertainty"]
        if verification
        else f"No photo pair submitted (officer note only); manual human review is required. {AI_DISCLAIMER}"
    )
    ai_model = verification["ai_model_version"] if verification else None
    ai_findings = verification["ai_findings"] if verification else []

    ev = EvidenceSubmission(
        evidence_id=f"EVD-{uuid.uuid4().hex[:16]}",
        grievance_id=grievance_id,
        task_id=req.task_id,
        submitted_by_user_id=user.id,
        repair_cycle=current_cycle,
        evidence_mode=mode,
        baseline_attachment_id=req.baseline_attachment_id,
        after_attachment_id=req.after_attachment_id,
        work_note=mask_pii(req.work_note.strip()),
        landmark_confirmed=bool(req.landmark_confirmed),
        uncertainty_flags=flags,
        review_decision="PENDING",
        ai_assessment_status=ai_status,
        ai_evidence_ids=evidence_ids,
        ai_uncertainty=ai_uncertainty,
        ai_model_version=ai_model,
        ai_findings=ai_findings,
    )
    ticket.rev = int(ticket.rev or 1) + 1
    ticket.updated_at = utcnow()
    db.add(ev)
    escalated_max = False
    verdict_val = verification.get("verdict") if verification else None
    if verdict_val == "SUSPICIOUS" and _effective_role(user.role) == "DUTY_OFFICER":
        new_count = int(ticket.evidence_attempt_count or 0) + 1
        max_att = int(ticket.max_evidence_attempts or 5)
        ticket.evidence_attempt_count = new_count
        if new_count >= max_att:
            escalate_max_evidence_attempts(db=db, ticket=ticket, offending_user=user)
            escalated_max = True
        else:
            flag_ticket_conflict(
                db=db,
                ticket=ticket,
                reason=f"E4 repair evidence flagged (SUSPICIOUS, attempt {new_count}/{max_att})",
                actor="EVIDENCE_VERIFIER",
                route_to_supervisor=True,
            )
    elif verification and verdict_val in ("SUSPICIOUS", "NEEDS_MORE_EVIDENCE"):
        flag_ticket_conflict(
            db=db,
            ticket=ticket,
            reason=f"E4 repair evidence flagged ({verdict_val})",
            actor="EVIDENCE_VERIFIER",
            route_to_supervisor=True,
        )
    db.commit()
    db.refresh(ev)
    db.refresh(ticket)

    verdict_label = verification["verdict"] if verification else "OFFICER_NOTE"
    log_ai_action(
        db=db,
        grievance_id=grievance_id,
        action_type="EVIDENCE_SUBMITTED",
        confidence=0.0 if ai_status != "COMPLETED" else 0.75,
        reasoning=f"Evidence {ev.evidence_id} submitted for independent review (cycle={current_cycle}, verdict={verdict_label}, ai_status={ai_status}, attempt={int(ticket.evidence_attempt_count or 0)}/{int(ticket.max_evidence_attempts or 5)}).",
        actor="HUMAN_OFFICER",
    )
    return _to_evidence_response(ev, ticket=ticket, escalated_to_supervisor=escalated_max)


@app.patch("/api/officer/evidence/{ev_id}/review", response_model=EvidenceResponse, tags=["Evidence & Review"])
def review_ticket_evidence(
    ev_id: str,
    req: EvidenceReviewRequest,
    reviewer: User = Depends(require_reviewer),
    db: Session = Depends(get_db),
):
    ev = db.query(EvidenceSubmission).filter(EvidenceSubmission.evidence_id == ev_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Evidence submission not found.")
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == ev.grievance_id).first()
    if not ticket or not _ticket_in_staff_scope(reviewer, ticket):
        raise HTTPException(status_code=404, detail="Evidence submission not found.")
    if ev.submitted_by_user_id == reviewer.id:
        raise HTTPException(status_code=403, detail="Self-review is prohibited; independent reviewer required.")
    if ev.repair_cycle != int(ticket.repair_cycle or 1):
        raise HTTPException(status_code=409, detail="Cannot review evidence from a superseded repair cycle.")

    now = utcnow()
    ev.review_decision = req.decision
    ev.reviewer_user_id = reviewer.id
    ev.review_reason = mask_pii(req.reason.strip())
    ev.reviewed_at = now
    db.add(
        EvidenceReviewHistory(
            evidence_id=ev.evidence_id,
            grievance_id=ev.grievance_id,
            reviewer_user_id=reviewer.id,
            decision=req.decision,
            reason=ev.review_reason,
            created_at=now,
        )
    )
    ticket.rev = int(ticket.rev or 1) + 1
    ticket.updated_at = now
    if req.decision in ("REJECTED", "NEEDS_MORE_EVIDENCE"):
        flag_ticket_conflict(
            db=db,
            ticket=ticket,
            reason=f"E4 evidence review marked {req.decision}",
            actor="HUMAN_OFFICER",
            route_to_supervisor=True,
            now=now,
        )
    db.commit()
    db.refresh(ev)

    log_ai_action(
        db=db,
        grievance_id=ev.grievance_id,
        action_type=f"EVIDENCE_{req.decision}",
        confidence=1.0,
        reasoning=f"Manual review of {ev.evidence_id}: {req.decision}.",
        actor="HUMAN_OFFICER",
    )
    return _to_evidence_response(ev)


# --- Officer Flow ---

@app.get("/api/officer/tickets", response_model=OfficerTicketListResponse, tags=["Officer"])
def list_officer_tickets(
    ticket_status: Optional[str] = Query(default=None, alias="status"),
    taluka: Optional[str] = Query(default=None),
    priority: Optional[str] = Query(default=None),
    department: Optional[str] = Query(default=None),
    department_id: Optional[str] = Query(default=None),
    queue: Optional[str] = Query(default=None),
    conflict_only: Optional[bool] = Query(default=None),
    search: Optional[str] = Query(default=None),
    limit: Optional[int] = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    query = db.query(GrievanceTicket)
    if ticket_status:
        query = query.filter(GrievanceTicket.status == ticket_status.upper())
    if taluka:
        query = query.filter(func.lower(GrievanceTicket.taluka) == taluka.strip().lower())
    if priority:
        query = query.filter(GrievanceTicket.priority == priority.upper())
    if department:
        query = query.filter(func.lower(GrievanceTicket.department) == department.strip().lower())
    if department_id:
        query = query.filter(func.upper(GrievanceTicket.department_id) == department_id.strip().upper())
    if conflict_only is True:
        query = query.filter(GrievanceTicket.has_conflict == True)  # noqa: E712
    elif conflict_only is False:
        query = query.filter(GrievanceTicket.has_conflict == False)  # noqa: E712

    tickets = query.order_by(GrievanceTicket.created_at.desc()).all()
    if search and search.strip():
        s_low = search.strip().lower()
        tickets = [
            t for t in tickets
            if s_low in f"{t.grievance_id} {t.ai_summary or ''} {t.masked_text or ''} {t.department or ''} {t.taluka or ''} {t.locality or ''} {t.conflict_reason or ''} {t.supervisor_queue_category or ''}".lower()
        ]

    role = _effective_role(user.role)
    q_mode = (queue or "").strip().lower()
    if role == "SENIOR_OFFICER":
        scoped = tickets
    elif role == "SUPERVISOR":
        # Global Supervisor has access across ALL departments.
        if q_mode == "all":
            scoped = tickets
        elif q_mode == "pending":
            scoped = [t for t in tickets if bool(t.pending_assignment) or t.assigned_to_user_id is None]
        elif q_mode == "unclassified":
            scoped = [
                t for t in tickets
                if (t.supervisor_queue_category or "") in ("UNCLASSIFIED", "LOW_CONFIDENCE", "AI_FAILURE", "INVALID_DEPARTMENT", "INACTIVE_DEPARTMENT")
            ]
        elif q_mode == "conflicts":
            scoped = [
                t for t in tickets
                if (t.supervisor_queue_category or "") in ("DEPT_CONFLICT", "POLICY_CONFLICT", "CITIZEN_DISPUTE")
                or (bool(t.has_conflict) and (t.supervisor_queue_category or "") not in ("INCORRECT_ASSIGNMENT", "HANDOFF_LOOP", "NO_AVAILABLE_OFFICER", "E4_ESCALATION"))
            ]
        elif q_mode == "incorrect":
            scoped = [t for t in tickets if (t.supervisor_queue_category or "") == "INCORRECT_ASSIGNMENT"]
        elif q_mode == "loops":
            scoped = [
                t for t in tickets
                if (t.supervisor_queue_category or "") == "HANDOFF_LOOP"
                or "loop" in (t.conflict_reason or "").lower()
            ]
        elif q_mode == "no_officer":
            scoped = [t for t in tickets if (t.supervisor_queue_category or "") == "NO_AVAILABLE_OFFICER"]
        elif q_mode == "escalated":
            scoped = [
                t for t in tickets
                if int(t.escalation_level or 0) >= 1
                or (t.supervisor_queue_category or "") in ("E4_ESCALATION", "SLA_ESCALATION", "HANDOFF_LOOP")
                or bool(t.needs_human_attention)
            ]
        else:
            # Default Global Supervisor queue: pending, conflicted, human-review, escalated, or unassigned.
            # Clean auto-assigned complaints do NOT clutter the supervisor queue!
            scoped = [
                t for t in tickets
                if (
                    bool(t.has_conflict)
                    or bool(t.pending_assignment)
                    or t.status == "HUMAN_REVIEW"
                    or int(t.escalation_level or 0) >= 1
                    or bool(t.needs_human_attention)
                    or t.assigned_to_user_id is None
                )
            ]
    else:
        # DUTY_OFFICER: tickets assigned directly to this officer, OR grievances where this officer
        # holds an actionable (non-BLOCKED) DepartmentTask (E3 parallel multi-department visibility!).
        if user.role == "OFFICER" and not user.department_id:
            scoped = [t for t in tickets if _ticket_in_staff_scope(user, t, db=db)]
        else:
            my_task_gids = {
                r[0]
                for r in db.query(DepartmentTask.grievance_id)
                .filter(
                    DepartmentTask.assigned_officer_id == user.id,
                    DepartmentTask.status != "BLOCKED",
                )
                .all()
            }
            scoped = [
                t for t in tickets
                if (
                    t.assigned_to_user_id == user.id
                    or t.grievance_id in my_task_gids
                    or (
                        t.assigned_to_user_id is None
                        and not bool(t.has_conflict)
                        and not bool(t.pending_assignment)
                        and t.status != "HUMAN_REVIEW"
                        and _ticket_in_staff_scope(user, t, db=db)
                    )
                )
            ]

    total_scoped = len(scoped)
    if limit is not None:
        scoped = scoped[offset : offset + limit]
    elif offset:
        scoped = scoped[offset:]

    ev_counts: Dict[str, int] = {}
    if scoped:
        gids = [t.grievance_id for t in scoped]
        ev_rows = (
            db.query(EvidenceSubmission.grievance_id, func.count(EvidenceSubmission.evidence_id))
            .filter(EvidenceSubmission.grievance_id.in_(gids))
            .group_by(EvidenceSubmission.grievance_id)
            .all()
        )
        att_rows = (
            db.query(Attachment.grievance_id, func.count(Attachment.attachment_id))
            .filter(Attachment.grievance_id.in_(gids))
            .group_by(Attachment.grievance_id)
            .all()
        )
        for g, c in ev_rows:
            ev_counts[g] = ev_counts.get(g, 0) + int(c or 0)
        for g, c in att_rows:
            ev_counts[g] = ev_counts.get(g, 0) + int(c or 0)

    return OfficerTicketListResponse(
        total=total_scoped,
        tickets=[
            _to_officer_item(
                t,
                ev_count=ev_counts.get(t.grievance_id, 0),
                progress=compute_grievance_task_progress(db, t.grievance_id),
            )
            for t in scoped
        ],
    )


@app.get("/api/departments", tags=["Supervisor"])
def list_departments(
    include_inactive: bool = Query(default=True),
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """List valid departments with active status and eligible Duty Officer counts."""
    del user
    rows = db.query(DepartmentDirectory).order_by(DepartmentDirectory.department_id.asc()).all()
    seen: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        did = (r.department_id or "").strip().upper()
        if not did:
            continue
        if did not in seen:
            seen[did] = {
                "department_id": did,
                "department_name": r.department_name or did,
                "is_active": bool(getattr(r, "is_active", True)),
                "active_duty_officers": 0,
            }
        else:
            if bool(getattr(r, "is_active", True)):
                seen[did]["is_active"] = True
    officers = (
        db.query(User)
        .filter(
            User.role.in_(("DUTY_OFFICER", "OFFICER")),
            User.is_active == True,  # noqa: E712
            User.is_verified == True,  # noqa: E712
            User.department_id.isnot(None),
        )
        .all()
    )
    for o in officers:
        od = (o.department_id or "").strip().upper()
        if od in seen:
            seen[od]["active_duty_officers"] += 1
    depts = list(seen.values())
    if not include_inactive:
        depts = [d for d in depts if d["is_active"]]
    return {"total": len(depts), "departments": depts}


@app.get("/api/supervisor/duty-officers", response_model=SupervisorDutyOfficerListResponse, tags=["Supervisor"])
def list_supervisor_duty_officers(
    department_id: Optional[str] = Query(default=None),
    grievance_id: Optional[str] = Query(default=None),
    user: User = Depends(require_reviewer),
    db: Session = Depends(get_db),
):
    """Return active DUTY_OFFICER accounts across all departments (or filtered by department_id)."""
    del user
    blocked_for_ticket: set[int] = set()
    if grievance_id:
        tk = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
        if tk:
            blocked_for_ticket = set(get_blocked_duty_officer_ids(tk))

    target_dept = (department_id or "").strip().upper() or None
    if target_dept:
        officers = list_active_department_duty_officers(db, target_dept, strict_taluka=False)
    else:
        officers = (
            db.query(User)
            .filter(
                User.role.in_(("DUTY_OFFICER", "OFFICER")),
                User.is_active == True,  # noqa: E712
                User.is_verified == True,  # noqa: E712
                User.department_id.isnot(None),
            )
            .order_by(User.department_id.asc(), User.id.asc())
            .all()
        )

    dept_names = {
        (r.department_id or "").strip().upper(): (r.department_name or r.department_id)
        for r in db.query(DepartmentDirectory).all()
    }
    ids = [o.id for o in officers]
    load_map: Dict[int, int] = {}
    if ids:
        rows = (
            db.query(GrievanceTicket.assigned_to_user_id, func.count(GrievanceTicket.grievance_id))
            .filter(
                GrievanceTicket.assigned_to_user_id.in_(ids),
                GrievanceTicket.status.in_(("OPEN", "IN_PROGRESS", "HUMAN_REVIEW")),
            )
            .group_by(GrievanceTicket.assigned_to_user_id)
            .all()
        )
        load_map = {int(uid): int(cnt) for uid, cnt in rows if uid is not None}

    items = [
        SupervisorDutyOfficerItem(
            user_id=o.id,
            name=o.name,
            email=o.email,
            department_id=o.department_id or "",
            department_name=dept_names.get((o.department_id or "").strip().upper(), o.department_id or ""),
            taluka=o.taluka,
            district=o.district or "Nanded",
            active_ticket_count=load_map.get(o.id, 0),
            is_available=bool(o.is_active and o.is_verified),
            disabled_for_ticket=(o.id in blocked_for_ticket),
        )
        for o in officers
    ]
    return SupervisorDutyOfficerListResponse(
        department_id=target_dept,
        total=len(items),
        duty_officers=items,
    )


@app.post("/api/supervisor/tickets/{grievance_id}/assign", response_model=SupervisorAssignResponse, tags=["Supervisor"])
def assign_ticket_as_supervisor(
    grievance_id: str,
    req: SupervisorAssignRequest,
    user: User = Depends(require_reviewer),
    db: Session = Depends(get_db),
):
    """Global Supervisor (or Senior Officer) assigns/reassigns a complaint to any valid active department's DUTY_OFFICER."""
    q = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id)
    if not IS_SQLITE:
        q = q.with_for_update()
    ticket = q.first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")

    target = db.query(User).filter(User.id == req.duty_officer_user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Duty officer not found.")
    if not target.is_active or not target.is_verified:
        raise HTTPException(status_code=400, detail="Target duty officer account is inactive or unverified.")
    if _effective_role(target.role) != "DUTY_OFFICER":
        raise HTTPException(status_code=400, detail="Target account must have the DUTY_OFFICER role.")

    chosen_dept = (req.department_id or ticket.department_id or target.department_id or "").strip().upper()
    if not target.department_id or not departments_match(target.department_id, chosen_dept):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Department mismatch: officer belongs to {target.department_id or 'none'}, selected department is {chosen_dept}.",
        )

    try:
        result = supervisor_assign_ticket(
            db,
            ticket,
            target,
            user,
            target_department_id=chosen_dept,
            note=req.note,
            expected_rev=req.expected_rev,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    db.commit()
    db.refresh(ticket)
    result["assigned_at"] = format_iso(ticket.assigned_at) or ""
    return SupervisorAssignResponse(**result)


@app.post("/api/officer/tickets/{grievance_id}/report-incorrect-assignment", tags=["Officer"])
def duty_officer_report_incorrect_assignment(
    grievance_id: str,
    req: IncorrectAssignmentRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Allow a Duty Officer to report an incorrect assignment; routes ownership review to Global Supervisor."""
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    if not _ticket_in_staff_scope(user, ticket, db=db):
        raise HTTPException(status_code=403, detail="You are not authorized to act on this grievance.")

    # Prevent duplicate loops of the same pending incorrect-assignment report.
    if (
        ticket.pending_assignment
        and ticket.supervisor_queue_category == "INCORRECT_ASSIGNMENT"
        and ticket.assigned_role == "SUPERVISOR"
    ):
        raise HTTPException(
            status_code=409,
            detail="This complaint is already pending Global Supervisor ownership review.",
        )

    sup = report_incorrect_assignment(db, ticket, user, req.reason)
    db.commit()
    db.refresh(ticket)
    return {
        "grievance_id": ticket.grievance_id,
        "has_conflict": bool(ticket.has_conflict),
        "pending_assignment": bool(ticket.pending_assignment),
        "supervisor_queue_category": ticket.supervisor_queue_category,
        "conflict_reason": ticket.conflict_reason,
        "assigned_role": ticket.assigned_role,
        "assigned_officer": ticket.assigned_officer,
        "routed_to_global_supervisor": sup is not None,
    }


@app.get("/api/supervisor/overview", tags=["Supervisor"])
def get_global_supervisor_overview(
    user: User = Depends(require_reviewer),
    db: Session = Depends(get_db),
):
    """Summary counts for all Global Supervisor dashboard sections + department workload + officer availability."""
    del user
    all_tickets = db.query(GrievanceTicket).all()
    counts = {
        "pending": 0,
        "unclassified": 0,
        "conflicts": 0,
        "incorrect": 0,
        "loops": 0,
        "no_officer": 0,
        "escalated": 0,
        "all": len(all_tickets),
    }
    dept_stats: Dict[str, Dict[str, Any]] = {}
    for r in db.query(DepartmentDirectory).all():
        did = (r.department_id or "").strip().upper()
        if did and did not in dept_stats:
            dept_stats[did] = {
                "department_id": did,
                "department_name": r.department_name or did,
                "is_active": bool(getattr(r, "is_active", True)),
                "total": 0,
                "open": 0,
                "pending_assignment": 0,
                "overdue": 0,
                "active_officers": 0,
            }

    now_utc = datetime.now(timezone.utc)
    for t in all_tickets:
        cat = t.supervisor_queue_category or ""
        if bool(t.pending_assignment) or t.assigned_to_user_id is None:
            counts["pending"] += 1
        if cat in ("UNCLASSIFIED", "LOW_CONFIDENCE", "AI_FAILURE", "INVALID_DEPARTMENT", "INACTIVE_DEPARTMENT"):
            counts["unclassified"] += 1
        if cat in ("DEPT_CONFLICT", "POLICY_CONFLICT", "CITIZEN_DISPUTE") or (
            bool(t.has_conflict) and cat not in ("INCORRECT_ASSIGNMENT", "HANDOFF_LOOP", "NO_AVAILABLE_OFFICER", "E4_ESCALATION")
        ):
            counts["conflicts"] += 1
        if cat == "INCORRECT_ASSIGNMENT":
            counts["incorrect"] += 1
        if cat == "HANDOFF_LOOP" or "loop" in (t.conflict_reason or "").lower():
            counts["loops"] += 1
        if cat == "NO_AVAILABLE_OFFICER":
            counts["no_officer"] += 1
        if int(t.escalation_level or 0) >= 1 or cat in ("E4_ESCALATION", "SLA_ESCALATION", "HANDOFF_LOOP") or bool(t.needs_human_attention):
            counts["escalated"] += 1

        did = (t.department_id or "").strip().upper() or "UNASSIGNED"
        ds = dept_stats.setdefault(
            did,
            {
                "department_id": did,
                "department_name": t.department or did,
                "is_active": True,
                "total": 0,
                "open": 0,
                "pending_assignment": 0,
                "overdue": 0,
                "active_officers": 0,
            },
        )
        ds["total"] += 1
        if t.status in ("OPEN", "IN_PROGRESS", "HUMAN_REVIEW"):
            ds["open"] += 1
        if t.pending_assignment:
            ds["pending_assignment"] += 1
        if t.sla_deadline and t.status not in ("RESOLVED", "CLOSED", "AUTO_RESOLVED"):
            dl = t.sla_deadline if t.sla_deadline.tzinfo is not None else t.sla_deadline.replace(tzinfo=timezone.utc)
            if dl < now_utc:
                ds["overdue"] += 1

    officers = (
        db.query(User)
        .filter(User.role.in_(("DUTY_OFFICER", "OFFICER")), User.is_active == True, User.is_verified == True)  # noqa: E712
        .all()
    )
    for o in officers:
        od = (o.department_id or "").strip().upper()
        if od in dept_stats:
            dept_stats[od]["active_officers"] += 1

    return {
        "counts": counts,
        "department_workload": sorted(dept_stats.values(), key=lambda x: (-x["pending_assignment"], -x["open"], x["department_id"])),
        "global_supervisor_active": pick_global_supervisor(db) is not None,
    }


@app.get("/api/supervisor/assignment-history", tags=["Supervisor"])
def list_assignment_history(
    grievance_id: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_reviewer),
    db: Session = Depends(get_db),
):
    del user
    q = db.query(AssignmentHistory)
    if grievance_id:
        q = q.filter(AssignmentHistory.grievance_id == grievance_id.strip())
    total = q.count()
    rows = (
        q.order_by(AssignmentHistory.created_at.desc(), AssignmentHistory.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {
        "total": total,
        "items": [
            AssignmentHistoryItem(
                id=r.id,
                grievance_id=r.grievance_id,
                task_id=r.task_id,
                event_type=r.event_type,
                from_department_id=r.from_department_id,
                to_department_id=r.to_department_id,
                from_user_id=r.from_user_id,
                to_user_id=r.to_user_id,
                from_label=r.from_label,
                to_label=r.to_label,
                actor_user_id=r.actor_user_id,
                actor_role=r.actor_role,
                actor_label=r.actor_label,
                reason=r.reason,
                ai_suggested_department_id=r.ai_suggested_department_id,
                ai_confidence=r.ai_confidence,
                created_at=format_iso(r.created_at) or "",
            ).model_dump()
            for r in rows
        ],
    }


@app.get("/api/admin/global-supervisor", tags=["Policy Admin"])
def get_global_supervisor_status(
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    """Return active Global Supervisor, any legacy supervisors, pending unassigned count, and DB uniqueness status."""
    del admin
    sups = db.query(User).filter(User.role == "SUPERVISOR").order_by(User.is_active.desc(), User.id.asc()).all()
    active_sups = [u for u in sups if bool(u.is_active)]
    pending_count = (
        db.query(func.count(GrievanceTicket.grievance_id))
        .filter(
            (GrievanceTicket.pending_assignment == True)  # noqa: E712
            | ((GrievanceTicket.assigned_role == "SUPERVISOR") & (GrievanceTicket.assigned_to_user_id.is_(None)))
        )
        .scalar()
        or 0
    )
    return {
        "active_count": len(active_sups),
        "needs_migration": len(active_sups) > 1 or any(bool(u.department_id) for u in active_sups),
        "pending_complaints": int(pending_count),
        "active_supervisor": (
            {
                "user_id": active_sups[0].id,
                "name": active_sups[0].name,
                "email": active_sups[0].email,
                "department_id": active_sups[0].department_id,
                "district": active_sups[0].district,
                "is_active": bool(active_sups[0].is_active),
                "mfa_enabled": bool(active_sups[0].mfa_enabled),
            }
            if len(active_sups) >= 1
            else None
        ),
        "all_supervisors": [
            {
                "user_id": u.id,
                "name": u.name,
                "email": u.email,
                "department_id": u.department_id,
                "taluka": u.taluka,
                "district": u.district,
                "is_active": bool(u.is_active),
                "is_verified": bool(u.is_verified),
            }
            for u in sups
        ],
    }


@app.post("/api/admin/users", status_code=status.HTTP_201_CREATED, tags=["Policy Admin"])
def admin_create_user(
    req: AdminCreateUserRequest,
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    """Admin-controlled user creation enforcing Global Supervisor & mandatory Duty Officer department rules."""
    email_norm = req.email.strip().lower()
    if "@" not in email_norm:
        raise HTTPException(status_code=422, detail="A valid email address is required.")
    if db.query(User).filter(func.lower(User.email) == email_norm).first():
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    dept_id = None
    taluka = (req.taluka or req.district or "Nanded").strip()
    district = (req.district or admin.district or "Nanded").strip()

    if req.role == "SUPERVISOR":
        # Global Supervisor: department NOT required and always stored as NULL; only 1 active allowed.
        dept_id = None
        taluka = district
        if db.query(User).filter(User.role == "SUPERVISOR", User.is_active == True).first():  # noqa: E712
            raise HTTPException(
                status_code=409,
                detail="An active Global Supervisor already exists. Use Replace Global Supervisor instead.",
            )
    elif req.role == "DUTY_OFFICER":
        dept_id = (req.department_id or "").strip().upper() or None
        if not dept_id:
            raise HTTPException(status_code=422, detail="Duty Officer requires a valid department_id.")
        d_exists, d_active, _ = get_department_info(db, dept_id)
        if not d_exists:
            raise HTTPException(status_code=422, detail=f"Invalid department_id: {dept_id}")
        if not d_active:
            raise HTTPException(status_code=422, detail=f"Department {dept_id} is currently inactive.")
    else:
        dept_id = None
        taluka = district

    salt = generate_salt()
    mfa_enc = encrypt_mfa_secret(req.mfa_secret) if req.mfa_secret else None
    new_user = User(
        role=req.role,
        email=email_norm,
        mobile_number=None,
        name=req.name.strip(),
        district=district,
        department_id=dept_id,
        taluka=taluka,
        salt=salt,
        password_hash=hash_secret(req.password, salt),
        is_active=True,
        is_verified=True,
        mfa_enabled=bool(mfa_enc),
        mfa_secret=mfa_enc,
        session_version=1,
        invited_by_user_id=admin.id,
    )
    db.add(new_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Duplicate active Global Supervisor or email conflict prevented by database constraint.",
        )
    db.refresh(new_user)

    _record_account_audit(
        db,
        "ADMIN_CREATED_USER",
        actor_user_id=admin.id,
        actor_label="POLICY_ADMIN",
        target_user_id=new_user.id,
        detail=f"Created {new_user.role} (dept={new_user.department_id or 'GLOBAL'}).",
    )
    db.commit()
    return {
        "user_id": new_user.id,
        "role": new_user.role,
        "name": new_user.name,
        "email": new_user.email,
        "department_id": new_user.department_id,
        "taluka": new_user.taluka,
        "district": new_user.district,
        "is_active": bool(new_user.is_active),
    }


@app.post("/api/admin/global-supervisor/replace", status_code=status.HTTP_200_OK, tags=["Policy Admin"])
def replace_global_supervisor(
    req: GlobalSupervisorReplaceRequest,
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    """Safely replace the active Global Supervisor without losing any pending complaints or history."""
    email_norm = req.email.strip().lower()
    if "@" not in email_norm:
        raise HTTPException(status_code=422, detail="A valid email address is required.")
    if db.query(User).filter(func.lower(User.email) == email_norm).first():
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    now = utcnow()
    old_sups = db.query(User).filter(User.role == "SUPERVISOR", User.is_active == True).all()  # noqa: E712
    old_ids = [s.id for s in old_sups]
    old_labels = [s.email or s.name for s in old_sups]
    for s in old_sups:
        s.is_active = False
        s.session_version = int(s.session_version or 1) + 1
    # Flush deactivation FIRST so DB partial unique index permits inserting the new active supervisor atomically.
    db.flush()

    salt = generate_salt()
    district = (req.district or admin.district or "Nanded").strip()
    mfa_enc = encrypt_mfa_secret(req.mfa_secret) if req.mfa_secret else None
    new_sup = User(
        role="SUPERVISOR",
        email=email_norm,
        mobile_number=None,
        name=req.name.strip(),
        district=district,
        department_id=None,
        taluka=district,
        salt=salt,
        password_hash=hash_secret(req.password, salt),
        is_active=True,
        is_verified=True,
        mfa_enabled=bool(mfa_enc),
        mfa_secret=mfa_enc,
        session_version=1,
        invited_by_user_id=admin.id,
    )
    db.add(new_sup)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Concurrent Global Supervisor replacement detected; please retry.")

    # Transfer ALL open/pending supervisor-owned complaints to the new Global Supervisor without losing history.
    pending_tickets = (
        db.query(GrievanceTicket)
        .filter(
            GrievanceTicket.status.notin_(["RESOLVED", "CLOSED", "AUTO_RESOLVED"]),
            (
                (GrievanceTicket.assigned_to_user_id.in_(old_ids) if old_ids else False)
                | ((GrievanceTicket.assigned_role == "SUPERVISOR") & (GrievanceTicket.assigned_to_user_id.is_(None)))
                | (GrievanceTicket.pending_assignment == True)  # noqa: E712
            ),
        )
        .all()
    )
    transferred = 0
    for tk in pending_tickets:
        if tk.assigned_role == "SUPERVISOR" or tk.pending_assignment or (tk.assigned_to_user_id in old_ids):
            prev_uid = tk.assigned_to_user_id
            prev_lbl = tk.assigned_officer
            tk.assigned_to_user_id = new_sup.id
            tk.assigned_officer = new_sup.email or new_sup.name
            tk.assigned_role = "SUPERVISOR"
            tk.updated_at = now
            record_assignment_history(
                db,
                grievance_id=tk.grievance_id,
                event_type="SUPERVISOR_REPLACED",
                from_department_id=tk.department_id,
                to_department_id=tk.department_id,
                from_user_id=prev_uid,
                to_user_id=new_sup.id,
                from_label=prev_lbl,
                to_label=tk.assigned_officer,
                actor_user_id=admin.id,
                actor_role="POLICY_ADMIN",
                actor_label=admin.email or admin.name,
                reason=req.reason.strip(),
                now=now,
            )
            transferred += 1

    _record_account_audit(
        db,
        "GLOBAL_SUPERVISOR_REPLACED",
        actor_user_id=admin.id,
        actor_label="POLICY_ADMIN",
        target_user_id=new_sup.id,
        detail=f"Replaced {old_labels or ['none']} with {new_sup.email}; transferred {transferred} open complaint(s). Reason: {req.reason.strip()}",
    )
    db.commit()
    ensure_global_supervisor_unique_index()
    return {
        "new_supervisor_user_id": new_sup.id,
        "email": new_sup.email,
        "name": new_sup.name,
        "deactivated_supervisor_ids": old_ids,
        "transferred_complaints": transferred,
    }


@app.post("/api/admin/global-supervisor/migrate", tags=["Policy Admin"])
def migrate_legacy_supervisors(
    req: GlobalSupervisorMigrateRequest,
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    """Safely consolidate legacy department-specific supervisors into 1 Global Supervisor without deleting users or history."""
    keep = db.query(User).filter(User.id == req.keep_user_id, User.role == "SUPERVISOR").first()
    if not keep:
        raise HTTPException(status_code=404, detail="Selected supervisor account not found.")

    now = utcnow()
    others = db.query(User).filter(User.role == "SUPERVISOR", User.id != keep.id, User.is_active == True).all()  # noqa: E712
    other_ids = [o.id for o in others]
    for o in others:
        o.is_active = False
        o.session_version = int(o.session_version or 1) + 1
    db.flush()

    keep.is_active = True
    keep.is_verified = True
    keep.department_id = None  # Clear legacy department scope -> Global Supervisor

    # Reassign any open supervisor-assigned complaints from deactivated legacy supervisors.
    transferred = 0
    if other_ids:
        tks = (
            db.query(GrievanceTicket)
            .filter(
                GrievanceTicket.status.notin_(["RESOLVED", "CLOSED", "AUTO_RESOLVED"]),
                GrievanceTicket.assigned_to_user_id.in_(other_ids),
            )
            .all()
        )
        for tk in tks:
            prev_uid = tk.assigned_to_user_id
            prev_lbl = tk.assigned_officer
            tk.assigned_to_user_id = keep.id
            tk.assigned_officer = keep.email or keep.name
            tk.assigned_role = "SUPERVISOR"
            tk.updated_at = now
            record_assignment_history(
                db,
                grievance_id=tk.grievance_id,
                event_type="SUPERVISOR_REPLACED",
                from_department_id=tk.department_id,
                to_department_id=tk.department_id,
                from_user_id=prev_uid,
                to_user_id=keep.id,
                from_label=prev_lbl,
                to_label=tk.assigned_officer,
                actor_user_id=admin.id,
                actor_role="POLICY_ADMIN",
                actor_label=admin.email or admin.name,
                reason=req.reason.strip(),
                now=now,
            )
            transferred += 1

    _record_account_audit(
        db,
        "GLOBAL_SUPERVISOR_MIGRATED",
        actor_user_id=admin.id,
        actor_label="POLICY_ADMIN",
        target_user_id=keep.id,
        detail=f"Kept user #{keep.id} as Global Supervisor; deactivated {other_ids}; transferred {transferred} ticket(s).",
    )
    db.commit()
    idx_ready = ensure_global_supervisor_unique_index()
    return {
        "kept_supervisor_user_id": keep.id,
        "deactivated_supervisor_ids": other_ids,
        "transferred_complaints": transferred,
        "unique_index_active": idx_ready,
    }


@app.patch("/api/admin/departments/{department_id}/status", tags=["Policy Admin"])
def set_department_status(
    department_id: str,
    req: DepartmentStatusRequest,
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    did = department_id.strip().upper()
    rows = db.query(DepartmentDirectory).filter(DepartmentDirectory.department_id == did).all()
    if not rows:
        raise HTTPException(status_code=404, detail=f"Department '{did}' not found.")
    for r in rows:
        r.is_active = bool(req.is_active)
    _record_account_audit(
        db,
        "DEPARTMENT_STATUS_UPDATED",
        actor_user_id=admin.id,
        actor_label="POLICY_ADMIN",
        detail=f"Set department {did} is_active={req.is_active}. Reason: {req.reason}",
    )
    db.commit()
    return {"department_id": did, "is_active": bool(req.is_active), "rows_updated": len(rows)}


@app.patch("/api/officer/tickets/{grievance_id}", response_model=OfficerTicketUpdateResponse, tags=["Officer"])
def update_officer_ticket(
    grievance_id: str,
    req: OfficerTicketUpdateRequest,
    background_tasks: BackgroundTasks,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket or not _ticket_in_staff_scope(user, ticket, db=db):
        raise HTTPException(status_code=404, detail="Grievance not found.")

    if req.status in ("RESOLVED", "CLOSED"):
        incomplete_tasks = get_incomplete_mandatory_tasks(db, grievance_id)
        if incomplete_tasks:
            summary_list = ", ".join(f"{t.task_id} ({t.department_name}: {t.status})" for t in incomplete_tasks[:5])
            raise HTTPException(
                status_code=409,
                detail=f"Cannot close/resolve grievance while mandatory linked tasks are incomplete: {summary_list}",
            )
        review_flagged = (
            db.query(DepartmentTask)
            .filter(
                DepartmentTask.grievance_id == grievance_id,
                DepartmentTask.is_mandatory == True,  # noqa: E712
                DepartmentTask.needs_review == True,  # noqa: E712
            )
            .all()
        )
        if review_flagged:
            names = ", ".join(t.task_id for t in review_flagged)
            raise HTTPException(
                status_code=409,
                detail=f"Cannot close/resolve grievance while dependent task(s) require review after reopen: {names}",
            )

    if req.status in ("RESOLVED", "CLOSED"):
        current_cycle = int(ticket.repair_cycle or 1)
        pending_or_rejected = (
            db.query(EvidenceSubmission)
            .filter(
                EvidenceSubmission.grievance_id == grievance_id,
                EvidenceSubmission.repair_cycle == current_cycle,
            )
            .order_by(EvidenceSubmission.created_at.desc())
            .first()
        )
        has_repair_photo = (
            db.query(Attachment.attachment_id)
            .filter(
                Attachment.grievance_id == grievance_id,
                Attachment.repair_cycle == current_cycle,
                Attachment.purpose.in_(["BEFORE", "AFTER"]),
                Attachment.scan_status != "REJECTED",
            )
            .first()
            is not None
        )
        if pending_or_rejected is not None and pending_or_rejected.review_decision != "APPROVED":
            raise HTTPException(
                status_code=409,
                detail="Latest repair evidence must be independently APPROVED before resolving.",
            )
        if has_repair_photo and pending_or_rejected is None:
            raise HTTPException(
                status_code=409,
                detail="Uploaded repair photograph(s) cannot resolve a grievance directly; submit an evidence bundle and obtain independent human approval first.",
            )

    ticket.status = req.status
    ticket.rev = int(ticket.rev or 1) + 1
    if req.resolution_notes is not None:
        ticket.resolution_notes = req.resolution_notes.strip()
    now = utcnow()
    ticket.updated_at = now
    if req.status in ("RESOLVED", "CLOSED") and not ticket.resolved_at:
        ticket.resolved_at = now
    db.commit()
    db.refresh(ticket)

    if req.status in ("RESOLVED", "CLOSED"):
        res_days = 1.0
        if ticket.created_at:
            created = ticket.created_at
            c_naive = created.replace(tzinfo=None)
            n_naive = now.replace(tzinfo=None)
            res_days = max(0.5, round((n_naive - c_naive).total_seconds() / 86400.0, 1))
        ok = persist_and_index_rag_case(
            db,
            {
                "grievance_id": ticket.grievance_id,
                "category_id": ticket.category_id or "",
                "taluka": ticket.taluka or "Nanded",
                "complaint_text": ticket.masked_text or ticket.ai_summary or "",
                "resolution_text": ticket.resolution_notes or "Resolved by officer.",
                "resolution_days": res_days,
            },
        )
        if ok:
            ticket.rag_indexed = True
            db.commit()
            db.refresh(ticket)
        background_tasks.add_task(_bg_dispatch_webhook, grievance_id, ticket.department_id or "", "TICKET_RESOLVED")

    log_ai_action(
        db=db,
        grievance_id=grievance_id,
        action_type=f"STATUS_{req.status}",
        confidence=1.0,
        reasoning=f"Updated by {user.email or user.name} to {req.status}. Notes: {ticket.resolution_notes}",
        actor="HUMAN_OFFICER",
    )

    return OfficerTicketUpdateResponse(
        grievance_id=ticket.grievance_id,
        status=ticket.status,
        resolution_notes=ticket.resolution_notes or "",
        updated_at=format_iso(ticket.updated_at) or "",
        rag_indexed=bool(ticket.rag_indexed),
    )


# --- Policy Admin Version Management Dashboard (Single Engine, Reuses extensions.policy) ---

def _ensure_v1_snapshot(db: Session) -> PolicySnapshot:
    existing = db.query(PolicySnapshot).filter(PolicySnapshot.version_id == "V1").first()
    if existing:
        return existing
    import hashlib
    import json

    depts = {
        d.department_id: {"name": d.department_name or d.department_id, "mock_id": f"MOCK-WEBHOOK-{d.department_id}"}
        for d in db.query(DepartmentDirectory).order_by(DepartmentDirectory.department_id.asc()).all()
    }
    cats = {
        c.category_id: {
            "label": c.subcategory_name or c.category_name,
            "dept": c.department_id,
            "days": max(1, int(c.sla_days or 3)),
            "sensitive": bool(c.sensitive),
            "hidden": bool(c.identity_hiding),
            "auto_ok": bool(c.auto_resolve_eligible) and not (bool(c.sensitive) or bool(c.identity_hiding)),
            "priority": (c.default_priority or "MEDIUM").upper(),
            "mode": "legacy",
            "sup": 24,
            "sen": 12,
            "required": [],
        }
        for c in db.query(CategoryMaster).order_by(CategoryMaster.category_id.asc()).all()
    }
    snap_data = {"departments": depts, "fields": {}, "categories": cats, "local_rules": {}}
    digest = hashlib.sha256(json.dumps(snap_data, sort_keys=True).encode("utf-8")).hexdigest()
    has_active = db.query(PolicySnapshot).filter(PolicySnapshot.is_active == True).first() is not None  # noqa: E712
    snap = PolicySnapshot(
        version_id="V1",
        version_num=1,
        content_digest=digest,
        is_active=(not has_active),
        snapshot_json=snap_data,
        activated_by_user_id=None,
        activated_at=utcnow(),
    )
    db.add(snap)
    db.commit()
    db.refresh(snap)
    return snap


def _serialize_policy_tables(tables) -> Dict[str, Any]:
    depts, fields, cats, local = tables
    return {
        "departments": depts,
        "fields": fields,
        "categories": cats,
        "local_rules": {f"{cat}|{taluka}": val for (cat, taluka), val in local.items()},
    }


def _deserialize_policy_tables(snap_json: Dict[str, Any]):
    local = {}
    for key, val in (snap_json.get("local_rules") or {}).items():
        if "|" in key:
            c, t = key.split("|", 1)
            local[(c, t)] = val
    return (
        snap_json.get("departments") or {},
        snap_json.get("fields") or {},
        snap_json.get("categories") or {},
        local,
    )


def _get_active_policy_tables(db: Session):
    snap = db.query(PolicySnapshot).filter(PolicySnapshot.is_active == True).first()  # noqa: E712
    if not snap or not snap.snapshot_json:
        return None, 1, None
    return snap.version_id, int(snap.version_num or 1), _deserialize_policy_tables(snap.snapshot_json)


def _has_active_live_patches(db: Session) -> bool:
    snap = db.query(PolicySnapshot).filter(PolicySnapshot.is_active == True).first()  # noqa: E712
    return bool(snap and isinstance(snap.snapshot_json, dict) and snap.snapshot_json.get("_applied_patch_digests"))


def _read_csv_part(upload: UploadFile) -> bytes:
    raw = upload.file.read(262145)
    if len(raw) > 262144:
        raise HTTPException(status_code=422, detail="CSV file exceeds 256 KiB limit.")
    return raw


@app.get("/api/admin/policy-versions", tags=["Policy Admin"])
def list_policy_versions(
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    del admin
    _ensure_v1_snapshot(db)
    snaps = db.query(PolicySnapshot).order_by(PolicySnapshot.version_num.asc()).all()
    rejections = db.query(PolicyRejectionLog).order_by(PolicyRejectionLog.id.desc()).limit(100).all()
    active_snap = next((s for s in snaps if s.is_active), snaps[-1])
    return {
        "active_version": active_snap.version_id,
        "demo_reset_enabled": os.getenv("HF_DEMO_RESET", "0") == "1",
        "versions": [
            {
                "version_id": s.version_id,
                "version_num": s.version_num,
                "content_digest": s.content_digest,
                "is_active": bool(s.is_active),
                "activated_at": format_iso(s.activated_at),
                "counts": {
                    "departments": len((s.snapshot_json or {}).get("departments") or {}),
                    "fields": len((s.snapshot_json or {}).get("fields") or {}),
                    "categories": len((s.snapshot_json or {}).get("categories") or {}),
                    "local_rules": len((s.snapshot_json or {}).get("local_rules") or {}),
                },
            }
            for s in snaps
        ],
        "rejections": [
            {
                "id": r.id,
                "version_id": r.version_id,
                "errors": r.errors_json or [],
                "created_at": format_iso(r.created_at),
            }
            for r in rejections
        ],
    }


@app.post("/api/admin/policy-versions/validate", tags=["Policy Admin"])
def validate_policy_snapshot(
    department_directory: UploadFile = File(...),
    fields: UploadFile = File(...),
    grievance_category_master: UploadFile = File(...),
    local_rules: UploadFile = File(...),
    version_id: str = Form(...),
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    from app.extensions import policy as policy_mod

    vid = (version_id or "").strip().upper()
    if vid not in ("V2", "V3", "V4"):
        raise HTTPException(status_code=422, detail="version_id must be V2, V3, or V4.")
    vnum = int(vid[1])
    parts = [_read_csv_part(f) for f in (department_directory, fields, grievance_category_master, local_rules)]
    parsed, errors = policy_mod.parse(vnum, parts)
    if errors:
        db.add(PolicyRejectionLog(version_id=vid, actor_user_id=admin.id, errors_json=errors))
        db.commit()
        raise HTTPException(status_code=422, detail=errors)
    digest, tables = parsed
    return {
        "valid": True,
        "version_id": vid,
        "content_digest": digest,
        "counts": {
            "departments": len(tables[0]),
            "fields": len(tables[1]),
            "categories": len(tables[2]),
            "local_rules": len(tables[3]),
        },
    }


@app.post("/api/admin/policy-versions/activate", tags=["Policy Admin"])
def activate_policy_snapshot(
    department_directory: UploadFile = File(...),
    fields: UploadFile = File(...),
    grievance_category_master: UploadFile = File(...),
    local_rules: UploadFile = File(...),
    version_id: str = Form(...),
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    from app.extensions import policy as policy_mod

    _ensure_v1_snapshot(db)
    vid = (version_id or "").strip().upper()
    if vid not in ("V2", "V3", "V4"):
        raise HTTPException(status_code=422, detail="version_id must be V2, V3, or V4.")
    vnum = int(vid[1])
    parts = [_read_csv_part(f) for f in (department_directory, fields, grievance_category_master, local_rules)]
    parsed, errors = policy_mod.parse(vnum, parts)
    if errors:
        # Log sanitized rejection without touching active policy or grievances.
        db.add(PolicyRejectionLog(version_id=vid, actor_user_id=admin.id, errors_json=errors))
        db.commit()
        raise HTTPException(status_code=422, detail=errors)

    digest, tables = parsed
    existing = db.query(PolicySnapshot).filter(PolicySnapshot.version_id == vid).first()
    if existing and existing.content_digest == digest:
        return {"active_version": vid, "noop": True, "affected_count": 0, "content_digest": digest}

    active_snap = db.query(PolicySnapshot).filter(PolicySnapshot.is_active == True).first()  # noqa: E712
    current_num = active_snap.version_num if active_snap else 1
    if vnum != current_num + 1:
        raise HTTPException(
            status_code=409,
            detail=f"Sequential activation required: active is V{current_num}, next must be V{current_num + 1}.",
        )

    now = utcnow()
    snap_json = _serialize_policy_tables(tables)
    if active_snap:
        active_snap.is_active = False
    snap = PolicySnapshot(
        version_id=vid,
        version_num=vnum,
        content_digest=digest,
        is_active=True,
        snapshot_json=snap_json,
        activated_by_user_id=admin.id,
        activated_at=now,
    )
    db.add(snap)

    # Atomically re-evaluate ONLY open grievances; preserve ID, created_at, evidence & history!
    open_tickets = (
        db.query(GrievanceTicket)
        .filter(GrievanceTicket.status.notin_(["RESOLVED", "AUTO_RESOLVED", "CLOSED"]))
        .order_by(GrievanceTicket.grievance_id.asc())
        .all()
    )
    affected = 0
    for tk in open_tickets:
        if tk.category_id not in tables[2]:
            continue
        old_ver = tk.policy_version or f"V{current_num}"
        old_dept = tk.department
        old_due = tk.sla_deadline
        submitted_at = _utc_aware(tk.created_at) or _utc_aware(now)
        ev = policy_mod.evaluate(tables, tk.category_id, tk.taluka or "Nanded", submitted_at, dict(tk.answers_json or {}))
        new_dept_name = tables[0][ev["dept"]]["name"] if ev["dept"] in tables[0] else old_dept
        new_due = ev["due"].replace(tzinfo=None) if IS_SQLITE else ev["due"]
        tk.policy_version = vid
        if not bool(tk.individual_override_active):
            tk.department_id = ev["dept"]
            tk.department = new_dept_name
            tk.sla_deadline = new_due
            if new_due is not None and _utc_aware(new_due) < _utc_aware(now):
                tk.sla_breach_risk = True
                tk.sla_risk_reason = f"Recalculated SLA deadline ({format_iso(new_due)}) is already in the past after policy {vid} update."
        else:
            new_dept_name = tk.department
            new_due = tk.sla_deadline
        ov_specs = dict(tk.override_field_specs_json or {})
        merged_missing = list(ev["missing"])
        ans_map = dict(tk.answers_json or {})
        for ok_k in ov_specs:
            if (ok_k not in ans_map or ans_map[ok_k] in (None, "")) and ok_k not in merged_missing:
                merged_missing.append(ok_k)
        tk.missing_fields_json = merged_missing
        if ev["review"] and tk.status == "OPEN":
            tk.status = "HUMAN_REVIEW"
        tk.rev = int(tk.rev or 1) + 1
        tk.updated_at = now
        db.add(
            PolicyImpactLog(
                grievance_id=tk.grievance_id,
                from_version=old_ver,
                to_version=vid,
                old_department=old_dept,
                new_department=new_dept_name,
                old_sla_deadline=old_due,
                new_sla_deadline=new_due,
                missing_fields_json=ev["missing"],
                review_required=bool(ev["review"]),
                created_at=now,
            )
        )
        db.add(
            AuditLog(
                grievance_id=tk.grievance_id,
                action_type="POLICY_REEVALUATED",
                actor="POLICY_ADMIN",
                model="policy-engine",
                confidence=1.0,
                timestamp=datetime.now(timezone.utc).isoformat(),
                reasoning=f"Re-evaluated {old_ver} -> {vid}: dept={new_dept_name}, missing={ev['missing']}, review={ev['review']}.",
            )
        )
        affected += 1

    _record_account_audit(
        db,
        "POLICY_VERSION_ACTIVATED",
        actor_user_id=admin.id,
        actor_label="POLICY_ADMIN",
        detail=f"Activated {vid} (digest={digest[:12]}...); re-evaluated {affected} open grievances.",
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing_after = db.query(PolicySnapshot).filter(PolicySnapshot.version_id == vid).first()
        if existing_after and existing_after.content_digest == digest:
            return {"active_version": vid, "noop": True, "affected_count": 0, "content_digest": digest}
        raise HTTPException(
            status_code=409,
            detail=f"Concurrent policy update conflict on {vid}; active policy unchanged.",
        )
    except Exception as exc:
        db.rollback()
        logger.exception("Policy migration failed for %s", vid)
        raise HTTPException(
            status_code=500,
            detail=f"Database failure during policy migration; rolled back cleanly ({type(exc).__name__}).",
        )
    return {"active_version": vid, "noop": False, "affected_count": affected, "content_digest": digest}


def _parse_override_deadline(raw: str) -> datetime:
    cleaned = (raw or "").strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="new_deadline must be a valid ISO date-time string.")
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Invalid new_deadline format: {raw!r}. Use ISO date-time (e.g. 2027-01-12T17:00).")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt_utc = dt.astimezone(timezone.utc)
    return dt_utc.replace(tzinfo=None) if IS_SQLITE else dt_utc


def _compute_current_sla_days(tk: GrievanceTicket) -> Optional[int]:
    if tk.override_sla_days is not None:
        return int(tk.override_sla_days)
    if tk.created_at and tk.sla_deadline:
        diff_h = (_utc_aware(tk.sla_deadline) - _utc_aware(tk.created_at)).total_seconds() / 3600.0
        if diff_h > 0:
            return max(1, int(round(diff_h / 24.0)))
    if tk.estimated_sla_hours:
        return max(1, int(round(float(tk.estimated_sla_hours) / 24.0)))
    return None


@app.get("/api/admin/grievances/{grievance_id}/summary", tags=["Policy Admin"])
def admin_fetch_grievance_summary(
    grievance_id: str,
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    """Fetch a single grievance summary for Policy Admin individual rescheduling/override."""
    del admin
    gid = grievance_id.strip()
    tk = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == gid).first()
    if not tk:
        raise HTTPException(status_code=404, detail=f"Grievance '{gid}' not found.")
    cat = db.query(CategoryMaster).filter(CategoryMaster.category_id == tk.category_id).first()
    hist_rows = (
        db.query(GrievanceOverrideHistory)
        .filter(GrievanceOverrideHistory.grievance_id == gid)
        .order_by(GrievanceOverrideHistory.created_at.desc(), GrievanceOverrideHistory.id.desc())
        .limit(20)
        .all()
    )
    return {
        "grievance_id": tk.grievance_id,
        "summary": tk.ai_summary or (tk.masked_text or "")[:120],
        "category_id": tk.category_id or "",
        "category_name": cat.category_name if cat else (tk.category_id or ""),
        "taluka": tk.taluka or "",
        "department_id": tk.department_id or "",
        "department": tk.department or "",
        "assigned_to_user_id": tk.assigned_to_user_id,
        "assigned_officer": tk.assigned_officer or "Unassigned",
        "assigned_role": tk.assigned_role or "",
        "created_at": format_iso(tk.created_at),
        "current_sla_days": _compute_current_sla_days(tk),
        "sla_deadline": format_iso(tk.sla_deadline),
        "prior_sla_deadline": format_iso(tk.prior_sla_deadline),
        "status": tk.status or "OPEN",
        "is_closed": (tk.status or "").upper() in ("RESOLVED", "CLOSED", "AUTO_RESOLVED"),
        "remaining_hours": _remaining_hours(tk.sla_deadline),
        "sla_breach_risk": bool(tk.sla_breach_risk),
        "rev": int(tk.rev or 1),
        "missing_fields": list(tk.missing_fields_json or []),
        "individual_override_active": bool(tk.individual_override_active),
        "override_history": [
            {
                "id": h.id,
                "scope": h.scope,
                "admin_email": h.admin_email,
                "previous_values": dict(h.previous_values_json or {}),
                "updated_values": dict(h.updated_values_json or {}),
                "reason": h.reason,
                "created_at": format_iso(h.created_at) or "",
            }
            for h in hist_rows
        ],
    }


def _validate_live_patch_common(req: LivePolicyPatchRequest, depts: dict, cats: dict) -> None:
    if not (req.reason or "").strip() or len((req.reason or "").strip()) < 3:
        raise HTTPException(status_code=422, detail="A mandatory update reason (min 3 characters) is required.")
    if req.sla_days is not None and req.new_deadline is not None and str(req.new_deadline).strip():
        raise HTTPException(
            status_code=422,
            detail="Conflicting deadline inputs: specify either New SLA Days or New Deadline, not both.",
        )
    if (
        req.department_id is None
        and req.sla_days is None
        and not (req.new_deadline and str(req.new_deadline).strip())
        and req.require_review is None
        and not req.add_required_fields
    ):
        raise HTTPException(
            status_code=422,
            detail="Live patch must specify at least one of: department_id, sla_days, new_deadline, require_review, add_required_fields.",
        )
    if req.department_id is not None and req.department_id not in depts:
        raise HTTPException(status_code=422, detail=f"Unknown department_id: {req.department_id}")
    for fd in req.add_required_fields:
        if fd.kind == "integer":
            if not re.fullmatch(r"-?\d{1,9}\.\.-?\d{1,9}", fd.rule):
                raise HTTPException(status_code=422, detail=f"Invalid integer range rule for '{fd.field_id}': {fd.rule}")
            lo, hi = map(int, fd.rule.split(".."))
            if lo > hi:
                raise HTTPException(status_code=422, detail=f"Invalid integer range bounds for '{fd.field_id}': {fd.rule}")
        elif fd.kind == "enum":
            opts = [a.strip() for a in fd.rule.split("|") if a.strip()]
            if len(opts) < 2 or len(opts) != len(set(opts)):
                raise HTTPException(status_code=422, detail=f"Invalid enum rule for '{fd.field_id}': {fd.rule}")
        elif fd.rule:
            raise HTTPException(status_code=422, detail=f"Field '{fd.field_id}' ({fd.kind}) must not define a constraint rule.")
    if not (req.grievance_id and req.grievance_id.strip()):
        if not req.category_id or req.category_id not in cats:
            raise HTTPException(status_code=422, detail=f"Unknown or missing category_id: {req.category_id}")


@app.post("/api/admin/policy-versions/live-patch/preview", tags=["Policy Admin"])
def preview_live_policy_patch(
    req: LivePolicyPatchRequest,
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    """Preview impact of an individual grievance override or bulk category/taluka policy update."""
    del admin
    _ensure_v1_snapshot(db)
    active_snap = db.query(PolicySnapshot).filter(PolicySnapshot.is_active == True).first()  # noqa: E712
    snap_json = (active_snap.snapshot_json if active_snap else {}) or {}
    depts = snap_json.get("departments", {})
    cats = snap_json.get("categories", {})
    _validate_live_patch_common(req, depts, cats)

    gid = (req.grievance_id or "").strip()
    if gid:
        tk = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == gid).first()
        if not tk:
            raise HTTPException(status_code=404, detail=f"Grievance '{gid}' not found. Preview aborted (no bulk fallback).")
        if (tk.status or "").upper() in ("RESOLVED", "CLOSED", "AUTO_RESOLVED"):
            raise HTTPException(status_code=409, detail=f"Grievance '{gid}' is already {tk.status} and cannot be modified.")
        submitted_at = _utc_aware(tk.created_at) or datetime.now(timezone.utc)
        new_due = tk.sla_deadline
        new_sla_days = _compute_current_sla_days(tk)
        if req.new_deadline and str(req.new_deadline).strip():
            new_due = _parse_override_deadline(req.new_deadline)
            new_sla_days = max(1, int(round((_utc_aware(new_due) - submitted_at).total_seconds() / 86400.0)))
        elif req.sla_days is not None:
            new_sla_dt = submitted_at + timedelta(days=int(req.sla_days))
            new_due = new_sla_dt.replace(tzinfo=None) if IS_SQLITE else new_sla_dt
            new_sla_days = int(req.sla_days)
        new_dept_id = req.department_id or tk.department_id
        new_dept_name = depts.get(new_dept_id, {}).get("name") or tk.department
        if new_dept_id and new_dept_id != tk.department_id:
            _, _, dn = get_department_info(db, new_dept_id)
            if dn:
                new_dept_name = dn
        return {
            "scope": "GRIEVANCE",
            "grievance_id": tk.grievance_id,
            "affected_count": 1,
            "current": {
                "department_id": tk.department_id,
                "department": tk.department,
                "sla_days": _compute_current_sla_days(tk),
                "sla_deadline": format_iso(tk.sla_deadline),
                "assigned_officer": tk.assigned_officer or "Unassigned",
                "status": tk.status,
                "missing_fields": list(tk.missing_fields_json or []),
            },
            "proposed": {
                "department_id": new_dept_id,
                "department": new_dept_name,
                "sla_days": new_sla_days,
                "sla_deadline": format_iso(new_due),
                "require_review": req.require_review,
                "add_required_fields": [fd.field_id for fd in req.add_required_fields],
            },
            "past_due": bool(new_due is not None and _utc_aware(new_due) < datetime.now(timezone.utc)),
            "reason": req.reason.strip(),
            "rev": int(tk.rev or 1),
        }

    # Bulk preview (CATEGORY + TALUKA or CATEGORY)
    if req.new_deadline and str(req.new_deadline).strip():
        raise HTTPException(status_code=422, detail="Explicit New Deadline is only supported for an individual Grievance ID.")
    taluka_clean = req.taluka.strip() if req.taluka else None
    q = db.query(GrievanceTicket).filter(
        GrievanceTicket.category_id == req.category_id,
        GrievanceTicket.status.notin_(["RESOLVED", "AUTO_RESOLVED", "CLOSED"]),
    )
    if taluka_clean:
        q = q.filter(func.lower(GrievanceTicket.taluka) == taluka_clean.lower())
    all_open = q.all()
    skipped_overridden = sum(1 for t in all_open if bool(t.individual_override_active))
    cat_entry = cats.get(req.category_id, {})
    return {
        "scope": "CATEGORY_TALUKA" if taluka_clean else "CATEGORY",
        "grievance_id": None,
        "category_id": req.category_id,
        "taluka": taluka_clean,
        "affected_count": len(all_open) - skipped_overridden,
        "skipped_individual_overrides": skipped_overridden,
        "current": {
            "department_id": cat_entry.get("dept"),
            "department": depts.get(cat_entry.get("dept"), {}).get("name") or cat_entry.get("dept"),
            "sla_days": cat_entry.get("days"),
        },
        "proposed": {
            "department_id": req.department_id or cat_entry.get("dept"),
            "department": depts.get(req.department_id or cat_entry.get("dept"), {}).get("name") or (req.department_id or cat_entry.get("dept")),
            "sla_days": req.sla_days if req.sla_days is not None else cat_entry.get("days"),
            "add_required_fields": [fd.field_id for fd in req.add_required_fields],
        },
        "reason": req.reason.strip(),
    }


@app.post("/api/admin/policy-versions/live-patch", tags=["Policy Admin"])
def apply_live_policy_patch(
    req: LivePolicyPatchRequest,
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    """Apply a live policy/schema update at runtime without server restart.

    Three strictly separated scopes:
    - GRIEVANCE (when `grievance_id` provided): overrides ONLY that single complaint;
      never touches global PolicySnapshot or other/future complaints; invalid ID never falls back to bulk.
    - CATEGORY_TALUKA (no `grievance_id`, `category_id` + `taluka`): taluka-isolated policy update.
    - CATEGORY (no `grievance_id`, `category_id` only): category-wide policy update.
    """
    import copy
    import hashlib
    import json
    from app.extensions import policy as policy_mod

    _ensure_v1_snapshot(db)
    active_snap = db.query(PolicySnapshot).filter(PolicySnapshot.is_active == True).first()  # noqa: E712
    if not active_snap or not active_snap.snapshot_json:
        raise HTTPException(status_code=409, detail="No active policy snapshot available.")

    snap_copy = copy.deepcopy(active_snap.snapshot_json)
    depts = snap_copy.setdefault("departments", {})
    fields = snap_copy.setdefault("fields", {})
    cats = snap_copy.setdefault("categories", {})
    local_rules = snap_copy.setdefault("local_rules", {})

    _validate_live_patch_common(req, depts, cats)

    gid = (req.grievance_id or "").strip()
    now = utcnow()

    # =========================================================================
    # SCOPE 1: INDIVIDUAL GRIEVANCE OVERRIDE (strictly isolated to 1 ticket!)
    # =========================================================================
    if gid:
        if req.idempotency_key:
            dup_ov = (
                db.query(GrievanceOverrideHistory)
                .filter(GrievanceOverrideHistory.idempotency_key == req.idempotency_key.strip())
                .first()
            )
            if dup_ov:
                return {
                    "scope": "GRIEVANCE",
                    "grievance_id": dup_ov.grievance_id,
                    "active_version": active_snap.version_id,
                    "noop": True,
                    "affected_count": 0,
                    "message": "Duplicate individual update ignored (already applied).",
                }

        tq = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == gid)
        if not IS_SQLITE:
            tq = tq.with_for_update()
        tk = tq.first()
        if not tk:
            raise HTTPException(status_code=404, detail=f"Grievance '{gid}' not found. Update aborted (no bulk fallback).")
        if (tk.status or "").upper() in ("RESOLVED", "CLOSED", "AUTO_RESOLVED"):
            raise HTTPException(status_code=409, detail=f"Grievance '{gid}' is already {tk.status} and cannot be modified.")
        if req.expected_rev is not None and int(tk.rev or 1) != int(req.expected_rev):
            raise HTTPException(
                status_code=409,
                detail=f"Stale revision for {gid} (expected rev {req.expected_rev}, current rev {int(tk.rev or 1)}). Please refresh.",
            )

        prev_vals = {
            "department_id": tk.department_id,
            "department": tk.department,
            "assigned_to_user_id": tk.assigned_to_user_id,
            "assigned_officer": tk.assigned_officer,
            "assigned_role": tk.assigned_role,
            "sla_days": _compute_current_sla_days(tk),
            "sla_deadline": format_iso(tk.sla_deadline),
            "status": tk.status,
            "missing_fields": list(tk.missing_fields_json or []),
        }
        submitted_at = _utc_aware(tk.created_at) or _utc_aware(now)
        old_due = tk.sla_deadline
        old_dept_id = tk.department_id
        old_uid = tk.assigned_to_user_id
        old_officer_label = tk.assigned_officer

        # Deadline / SLA recalculation from ORIGINAL submission timestamp (never resets age!)
        if req.new_deadline and str(req.new_deadline).strip():
            new_due = _parse_override_deadline(req.new_deadline)
            tk.prior_sla_deadline = old_due
            tk.sla_deadline = new_due
            tk.override_deadline = new_due
            tk.override_sla_days = max(1, int(round((_utc_aware(new_due) - submitted_at).total_seconds() / 86400.0)))
        elif req.sla_days is not None:
            new_due_aware = submitted_at + timedelta(days=int(req.sla_days))
            new_due = new_due_aware.replace(tzinfo=None) if IS_SQLITE else new_due_aware
            tk.prior_sla_deadline = old_due
            tk.sla_deadline = new_due
            tk.override_sla_days = int(req.sla_days)
            tk.override_deadline = None

        past_due = bool(tk.sla_deadline is not None and _utc_aware(tk.sla_deadline) < _utc_aware(now))
        if past_due:
            tk.sla_breach_risk = True
            tk.sla_risk_reason = f"Individual override deadline ({format_iso(tk.sla_deadline)}) is already in the past."
        # NOTE: NEVER erase existing sla_breach_risk or EscalationEvent rows when extending deadlines!

        # Optional Department reassignment (auto-assigns least-loaded eligible Duty Officer or Global Supervisor!)
        dept_changed = bool(req.department_id and req.department_id != tk.department_id)
        if dept_changed:
            new_dept_id = req.department_id.strip().upper()
            d_exists, d_active, d_name = get_department_info(db, new_dept_id)
            if not d_exists:
                raise HTTPException(status_code=422, detail=f"Department '{new_dept_id}' does not exist.")
            if not d_active:
                raise HTTPException(status_code=422, detail=f"Department '{new_dept_id}' is inactive.")
            tk.department_id = new_dept_id
            tk.department = d_name or depts.get(new_dept_id, {}).get("name") or new_dept_id
            new_off = pick_least_loaded_duty_officer(db, new_dept_id, tk.taluka)
            if new_off is not None:
                tk.assigned_to_user_id = new_off.id
                tk.assigned_officer = new_off.email or new_off.name
                tk.assigned_role = "DUTY_OFFICER"
                tk.pending_assignment = False
                create_notification(
                    db=db,
                    user_id=new_off.id,
                    grievance_id=tk.grievance_id,
                    notif_type="ASSIGNMENT",
                    title=f"Reassigned by Policy Admin: {tk.grievance_id}",
                    message=f"Moved from {old_dept_id} to {tk.department}. Reason: {req.reason.strip()}",
                )
            else:
                gs = pick_global_supervisor(db)
                tk.assigned_role = "SUPERVISOR"
                tk.pending_assignment = True
                tk.supervisor_queue_category = "NO_AVAILABLE_OFFICER"
                tk.has_conflict = True
                tk.conflict_reason = f"Admin reassigned {tk.grievance_id} to {new_dept_id} with no active duty officer."
                if gs is not None:
                    tk.assigned_to_user_id = gs.id
                    tk.assigned_officer = gs.email or gs.name
                    create_notification(
                        db=db,
                        user_id=gs.id,
                        grievance_id=tk.grievance_id,
                        notif_type="CONFLICT_REVIEW",
                        title=f"Manual Assignment Required: {tk.grievance_id}",
                        message=tk.conflict_reason,
                    )
                else:
                    tk.assigned_to_user_id = None
                    tk.assigned_officer = "Pending Global Supervisor"
            tk.assigned_at = now
            if old_uid and old_uid != tk.assigned_to_user_id:
                create_notification(
                    db=db,
                    user_id=old_uid,
                    grievance_id=tk.grievance_id,
                    notif_type="REASSIGNED_AWAY",
                    title=f"Complaint Reassigned: {tk.grievance_id}",
                    message=f"Admin moved this complaint to {tk.department}. Reason: {req.reason.strip()}",
                )
            record_assignment_history(
                db,
                grievance_id=tk.grievance_id,
                event_type="REASSIGNED",
                from_department_id=old_dept_id,
                to_department_id=new_dept_id,
                from_user_id=old_uid,
                to_user_id=tk.assigned_to_user_id,
                from_label=old_officer_label,
                to_label=tk.assigned_officer,
                actor_user_id=admin.id,
                actor_role="POLICY_ADMIN",
                actor_label=admin.email or admin.name,
                reason=f"Individual Admin Override: {req.reason.strip()}",
                now=now,
            )

        # Individual-only required dynamic fields (never modifies global PolicySnapshot!)
        if req.add_required_fields:
            ov_specs = dict(tk.override_field_specs_json or {})
            cur_missing = list(tk.missing_fields_json or [])
            cur_answers = dict(tk.answers_json or {})
            for fd in req.add_required_fields:
                ov_specs[fd.field_id] = {"prompt": fd.prompt.strip(), "kind": fd.kind, "rule": fd.rule.strip()}
                already_answered = fd.field_id in cur_answers and cur_answers[fd.field_id] not in (None, "")
                if not already_answered and fd.field_id not in cur_missing:
                    cur_missing.append(fd.field_id)
            tk.override_field_specs_json = ov_specs
            tk.missing_fields_json = cur_missing

        if req.require_review and tk.status == "OPEN":
            tk.status = "HUMAN_REVIEW"
            tk.needs_human_attention = True

        tk.individual_override_active = True
        tk.rev = int(tk.rev or 1) + 1
        tk.updated_at = now

        if tk.citizen_user_id:
            create_notification(
                db=db,
                user_id=tk.citizen_user_id,
                grievance_id=tk.grievance_id,
                notif_type="GRIEVANCE_UPDATED",
                title=f"Complaint Updated: {tk.grievance_id}",
                message=f"Updated schedule/routing ({tk.department}, due {format_iso(tk.sla_deadline)}). Reason: {req.reason.strip()}",
            )

        updated_vals = {
            "department_id": tk.department_id,
            "department": tk.department,
            "assigned_to_user_id": tk.assigned_to_user_id,
            "assigned_officer": tk.assigned_officer,
            "assigned_role": tk.assigned_role,
            "sla_days": _compute_current_sla_days(tk),
            "sla_deadline": format_iso(tk.sla_deadline),
            "status": tk.status,
            "missing_fields": list(tk.missing_fields_json or []),
            "past_due": past_due,
        }
        db.add(
            GrievanceOverrideHistory(
                grievance_id=tk.grievance_id,
                admin_user_id=admin.id,
                admin_email=admin.email,
                scope="GRIEVANCE",
                idempotency_key=(req.idempotency_key.strip() if req.idempotency_key else None),
                previous_values_json=prev_vals,
                updated_values_json=updated_vals,
                reason=req.reason.strip(),
                created_at=now,
            )
        )
        db.add(
            AuditLog(
                grievance_id=tk.grievance_id,
                action_type="INDIVIDUAL_GRIEVANCE_OVERRIDE",
                actor=admin.email or "POLICY_ADMIN",
                model="policy-engine",
                confidence=1.0,
                timestamp=datetime.now(timezone.utc).isoformat(),
                reasoning=(
                    f"Individual override applied ({req.reason.strip()}): "
                    f"dept={prev_vals['department']}->{tk.department}, "
                    f"due={prev_vals['sla_deadline']}->{format_iso(tk.sla_deadline)}, "
                    f"missing={tk.missing_fields_json}."
                ),
            )
        )
        db.commit()
        db.refresh(tk)
        return {
            "scope": "GRIEVANCE",
            "grievance_id": tk.grievance_id,
            "active_version": active_snap.version_id,
            "noop": False,
            "affected_count": 1,
            "affected_cases": [updated_vals | {"grievance_id": tk.grievance_id}],
            "rev": int(tk.rev or 1),
            "message": f"Individual override applied to {tk.grievance_id}. Global policy & other complaints untouched.",
        }

    # =========================================================================
    # SCOPE 2 & 3: CATEGORY + TALUKA / CATEGORY BULK LIVE POLICY PATCH
    # =========================================================================
    if req.new_deadline and str(req.new_deadline).strip():
        raise HTTPException(status_code=422, detail="Explicit New Deadline is only supported for an individual Grievance ID.")

    # Compute deterministic patch digest for idempotent duplicate-patch prevention
    patch_payload = req.model_dump(mode="json", exclude={"idempotency_key", "expected_rev"})
    patch_digest = hashlib.sha256(
        json.dumps(patch_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    applied_digests = list(snap_copy.get("_applied_patch_digests") or [])
    if patch_digest in applied_digests:
        return {
            "scope": "CATEGORY_TALUKA" if req.taluka else "CATEGORY",
            "active_version": active_snap.version_id,
            "noop": True,
            "affected_count": 0,
            "patch_digest": patch_digest,
            "message": "Duplicate live policy patch ignored (already applied).",
        }

    # Apply new field definitions + category required fields
    cat_entry = cats[req.category_id]
    existing_req = list(cat_entry.get("required") or [])
    for fd in req.add_required_fields:
        fields[fd.field_id] = {"prompt": fd.prompt.strip(), "kind": fd.kind, "rule": fd.rule.strip()}
        if fd.field_id not in existing_req:
            existing_req.append(fd.field_id)
    cat_entry["required"] = existing_req

    # Apply location-specific local rule vs global category rule
    taluka_clean = req.taluka.strip() if req.taluka else None
    if taluka_clean:
        lr_key = f"{req.category_id}|{taluka_clean}"
        cur_lr = dict(local_rules.get(lr_key) or {
            "dept": cat_entry.get("dept"),
            "days": int(cat_entry.get("days") or 5),
            "review": bool(cat_entry.get("sensitive") or cat_entry.get("hidden") or not cat_entry.get("auto_ok", True)),
        })
        if req.department_id is not None:
            cur_lr["dept"] = req.department_id
        if req.sla_days is not None:
            cur_lr["days"] = int(req.sla_days)
        if req.require_review is not None:
            cur_lr["review"] = bool(req.require_review)
        local_rules[lr_key] = cur_lr
    else:
        if req.department_id is not None:
            cat_entry["dept"] = req.department_id
        if req.sla_days is not None:
            cat_entry["days"] = int(req.sla_days)
        if req.require_review is not None:
            if cat_entry.get("sensitive") or cat_entry.get("hidden"):
                if not req.require_review:
                    raise HTTPException(
                        status_code=422,
                        detail="Cannot disable mandatory review for a sensitive/protected category.",
                    )
            cat_entry["auto_ok"] = not bool(req.require_review)

    applied_digests.append(patch_digest)
    snap_copy["_applied_patch_digests"] = applied_digests
    new_digest = hashlib.sha256(
        json.dumps(snap_copy, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    tables = _deserialize_policy_tables(snap_copy)
    now = utcnow()
    affected_cases: List[Dict[str, Any]] = []

    try:
        active_snap.snapshot_json = snap_copy
        active_snap.content_digest = new_digest
        active_snap.activated_by_user_id = admin.id
        active_snap.activated_at = now

        q = db.query(GrievanceTicket).filter(
            GrievanceTicket.category_id == req.category_id,
            GrievanceTicket.status.notin_(["RESOLVED", "AUTO_RESOLVED", "CLOSED"]),
        )
        if taluka_clean:
            q = q.filter(func.lower(GrievanceTicket.taluka) == taluka_clean.lower())
        open_tickets = q.order_by(GrievanceTicket.grievance_id.asc()).all()

        for tk in open_tickets:
            if bool(tk.individual_override_active):
                continue
            old_dept = tk.department
            old_due = tk.sla_deadline
            submitted_at = _utc_aware(tk.created_at) or _utc_aware(now)
            ev = policy_mod.evaluate(
                tables,
                tk.category_id,
                tk.taluka or "Nanded",
                submitted_at,
                dict(tk.answers_json or {}),
            )
            new_dept_name = tables[0][ev["dept"]]["name"] if ev["dept"] in tables[0] else old_dept
            new_due = ev["due"].replace(tzinfo=None) if IS_SQLITE else ev["due"]
            tk.policy_version = active_snap.version_id
            tk.department_id = ev["dept"]
            tk.department = new_dept_name
            tk.sla_deadline = new_due
            tk.missing_fields_json = ev["missing"]
            past_due = bool(new_due is not None and _utc_aware(new_due) < _utc_aware(now))
            if past_due:
                tk.sla_breach_risk = True
                tk.sla_risk_reason = f"Recalculated SLA deadline ({format_iso(new_due)}) is already in the past after live policy patch."
            if ev["review"] and tk.status == "OPEN":
                tk.status = "HUMAN_REVIEW"
            tk.rev = int(tk.rev or 1) + 1
            tk.updated_at = now

            db.add(
                PolicyImpactLog(
                    grievance_id=tk.grievance_id,
                    from_version=active_snap.version_id,
                    to_version=active_snap.version_id,
                    old_department=old_dept,
                    new_department=new_dept_name,
                    old_sla_deadline=old_due,
                    new_sla_deadline=new_due,
                    missing_fields_json=ev["missing"],
                    review_required=bool(ev["review"]),
                    created_at=now,
                )
            )
            db.add(
                AuditLog(
                    grievance_id=tk.grievance_id,
                    action_type="POLICY_REEVALUATED",
                    actor="POLICY_ADMIN",
                    model="policy-engine",
                    confidence=1.0,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    reasoning=(
                        f"Live policy patch applied ({req.reason}): dept={old_dept}->{new_dept_name}, "
                        f"due={format_iso(new_due)}, missing={ev['missing']}, past_due={past_due}."
                    ),
                )
            )
            affected_cases.append({
                "grievance_id": tk.grievance_id,
                "department_id": tk.department_id,
                "department": tk.department,
                "sla_deadline": format_iso(tk.sla_deadline),
                "missing_fields": list(tk.missing_fields_json or []),
                "past_due": past_due,
            })

        _record_account_audit(
            db,
            "POLICY_LIVE_PATCH_APPLIED",
            actor_user_id=admin.id,
            actor_label="POLICY_ADMIN",
            detail=f"Live patch on {req.category_id} (taluka={taluka_clean or 'ALL'}, digest={patch_digest[:12]}); migrated {len(affected_cases)} open cases.",
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Concurrent live policy patch conflict; active policy unchanged.")
    except Exception as exc:
        db.rollback()
        logger.exception("Live policy patch failed")
        raise HTTPException(
            status_code=500,
            detail=f"Database failure during live policy patch; rolled back cleanly ({type(exc).__name__}).",
        )

    return {
        "active_version": active_snap.version_id,
        "noop": False,
        "patch_digest": patch_digest,
        "affected_count": len(affected_cases),
        "affected_cases": affected_cases,
    }


@app.get("/api/admin/policy-versions/compare", tags=["Policy Admin"])
def compare_policy_versions(
    from_v: str = Query(..., pattern="^V[1-4]$"),
    to_v: str = Query(..., pattern="^V[1-4]$"),
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    del admin
    _ensure_v1_snapshot(db)
    s_from = db.query(PolicySnapshot).filter(PolicySnapshot.version_id == from_v).first()
    s_to = db.query(PolicySnapshot).filter(PolicySnapshot.version_id == to_v).first()
    if not s_from or not s_to:
        raise HTTPException(status_code=404, detail="One or both policy versions have not been activated yet.")

    a = s_from.snapshot_json or {}
    b = s_to.snapshot_json or {}

    def diff_map(map_a: Dict[str, Any], map_b: Dict[str, Any]):
        added = sorted(k for k in map_b if k not in map_a)
        removed = sorted(k for k in map_a if k not in map_b)
        changed = [
            {"key": k, "from": map_a[k], "to": map_b[k]}
            for k in sorted(set(map_a) & set(map_b))
            if map_a[k] != map_b[k]
        ]
        return {"added": added, "removed": removed, "changed": changed}

    return {
        "from_version": from_v,
        "to_version": to_v,
        "departments": diff_map(a.get("departments") or {}, b.get("departments") or {}),
        "fields": diff_map(a.get("fields") or {}, b.get("fields") or {}),
        "categories": diff_map(a.get("categories") or {}, b.get("categories") or {}),
        "local_rules": diff_map(a.get("local_rules") or {}, b.get("local_rules") or {}),
    }


@app.post("/api/admin/policy-versions/demo-reset", tags=["Policy Admin"])
def demo_reset_policy_versions(
    req: PolicyDemoResetRequest,
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    """Isolated demo reset back to V1. Strictly gated by HF_DEMO_RESET=1.

    Preserves ALL grievance IDs, original submission timestamps, evidence records,
    and append-only audit logs!
    """
    del req
    if os.getenv("HF_DEMO_RESET", "0") != "1":
        raise HTTPException(
            status_code=403,
            detail="Demo reset is disabled outside isolated demo environments (set HF_DEMO_RESET=1).",
        )
    v1_snap = _ensure_v1_snapshot(db)
    v1_tables = _deserialize_policy_tables(v1_snap.snapshot_json or {})

    # Remove only V2..V4 snapshots so V1->V4 demo can be replayed cleanly.
    db.query(PolicySnapshot).filter(PolicySnapshot.version_num > 1).delete(synchronize_session=False)
    v1_snap.is_active = True

    # Re-evaluate open grievances back to V1 while preserving IDs, timestamps, evidence & history!
    now = utcnow()
    open_tickets = (
        db.query(GrievanceTicket)
        .filter(GrievanceTicket.status.notin_(["RESOLVED", "AUTO_RESOLVED", "CLOSED"]))
        .all()
    )
    from app.extensions import policy as policy_mod

    for tk in open_tickets:
        if tk.category_id not in v1_tables[2]:
            continue
        submitted_at = _utc_aware(tk.created_at) or _utc_aware(now)
        ev = policy_mod.evaluate(v1_tables, tk.category_id, tk.taluka or "Nanded", submitted_at, {})
        tk.policy_version = "V1"
        tk.department_id = ev["dept"]
        tk.department = v1_tables[0][ev["dept"]]["name"] if ev["dept"] in v1_tables[0] else tk.department
        tk.sla_deadline = ev["due"].replace(tzinfo=None) if IS_SQLITE else ev["due"]
        tk.missing_fields_json = []
        tk.rev = int(tk.rev or 1) + 1
        tk.updated_at = now
        db.add(
            AuditLog(
                grievance_id=tk.grievance_id,
                action_type="DEMO_RESET_TO_V1",
                actor="POLICY_ADMIN",
                model="policy-engine",
                confidence=1.0,
                timestamp=datetime.now(timezone.utc).isoformat(),
                reasoning="Isolated demo reset re-applied V1 baseline; original ID, timestamps, evidence, and audit history preserved.",
            )
        )
    _record_account_audit(
        db,
        "POLICY_DEMO_RESET_V1",
        actor_user_id=admin.id,
        actor_label="POLICY_ADMIN",
        detail=f"Reset active policy to V1 and re-evaluated {len(open_tickets)} open tickets (history/evidence preserved).",
    )
    db.commit()
    return {"active_version": "V1", "reset_open_cases": len(open_tickets)}


@app.get("/api/admin/policy-versions/{version_id}", tags=["Policy Admin"])
def preview_policy_version(
    version_id: str,
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    del admin
    _ensure_v1_snapshot(db)
    vid = version_id.strip().upper()
    snap = db.query(PolicySnapshot).filter(PolicySnapshot.version_id == vid).first()
    if not snap:
        raise HTTPException(status_code=404, detail="Policy version not found.")
    return {
        "version_id": snap.version_id,
        "version_num": snap.version_num,
        "content_digest": snap.content_digest,
        "is_active": bool(snap.is_active),
        "activated_at": format_iso(snap.activated_at),
        "read_only": True,
        "snapshot": snap.snapshot_json,
    }


@app.get("/api/admin/policy-versions/{version_id}/impact", tags=["Policy Admin"])
def policy_version_impact(
    version_id: str,
    admin: User = Depends(require_policy_admin),
    db: Session = Depends(get_db),
):
    """Sanitized affected-grievance report (never exposes raw complaint text or citizen PII)."""
    del admin
    vid = version_id.strip().upper()
    rows = (
        db.query(PolicyImpactLog)
        .filter(PolicyImpactLog.to_version == vid)
        .order_by(PolicyImpactLog.id.desc())
        .all()
    )
    out = []
    for r in rows:
        tk = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == r.grievance_id).first()
        ev_count = db.query(func.count(EvidenceSubmission.evidence_id)).filter(EvidenceSubmission.grievance_id == r.grievance_id).scalar() or 0
        audit_count = db.query(func.count(AuditLog.id)).filter(AuditLog.grievance_id == r.grievance_id).scalar() or 0
        out.append(
            {
                "grievance_id": r.grievance_id,
                "original_submitted_at": format_iso(tk.created_at) if tk else None,
                "from_version": r.from_version,
                "to_version": r.to_version,
                "old_department": r.old_department,
                "new_department": r.new_department,
                "old_sla_deadline": format_iso(r.old_sla_deadline),
                "new_sla_deadline": format_iso(r.new_sla_deadline),
                "missing_fields": r.missing_fields_json or [],
                "review_required": bool(r.review_required),
                "evidence_count": ev_count,
                "audit_count": audit_count,
            }
        )
    return {"version_id": vid, "total_affected": len(out), "cases": out}


# --- Webhooks ---

@app.get("/api/webhooks/logs", response_model=List[WebhookLogItem], tags=["Webhooks"])
def list_webhook_logs(user: User = Depends(require_officer), db: Session = Depends(get_db)):
    logs = db.query(WebhookLog).order_by(WebhookLog.id.desc()).limit(50).all()
    return [
        WebhookLogItem(
            id=l.id,
            grievance_id=l.grievance_id or "",
            event_type=l.event_type or "",
            target_url=l.target_url or "",
            channel=l.channel or "",
            payload=l.payload if isinstance(l.payload, dict) else None,
            status_code=l.status_code or 0,
            delivery_status=l.delivery_status or "PENDING",
            response_body=l.response_body,
            attempt_count=l.attempt_count or 1,
            signature=l.signature,
            timestamp=l.timestamp or "",
        )
        for l in logs
    ]


@app.post("/api/webhooks/mock-receiver", tags=["Webhooks"])
@app.post("/api/mock-webhook-receiver", tags=["Webhooks"])
async def mock_webhook_receiver(request: Request, db: Session = Depends(get_db)):
    _check_rate_limit(db, f"mockwh:ip:{_client_ip(request)}", 60)
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Valid JSON body required.")
    return {
        "received": True,
        "event": request.headers.get("X-Webhook-Event"),
        "grievance_id": request.headers.get("X-Grievance-Id"),
        "signature_present": bool(request.headers.get("X-Webhook-Signature")),
        "keys": sorted(body.keys()) if isinstance(body, dict) else [],
    }


# --- AI Chatbot ---

def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


@app.post("/api/chat", response_model=ChatResponse, tags=["Chatbot"])
async def chat_with_gemini(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Handle multi-turn AI assistant chat requests securely via Google Gemini (authenticated users only)."""
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_REQUEST_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Request payload is too large. Please shorten your message.",
                )
        except ValueError:
            pass

    raw_body = await request.body()
    if len(raw_body) > MAX_REQUEST_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Request payload is too large. Please shorten your message.",
        )

    client_ip = _get_client_ip(request)
    allowed, retry_after = rate_limiter.check(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="You are sending messages too quickly. Please wait a moment and try again.",
            headers={"Retry-After": str(retry_after)},
        )

    try:
        payload = ChatRequest.model_validate_json(raw_body)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid chat request. Please provide a non-empty message (max 4,000 characters).",
        )

    if not payload.message.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a message before sending.",
        )

    adv_chat = detect_adversarial_intent(payload.message)
    if adv_chat["detected"]:
        record_security_event(
            db=db,
            event_type="CHAT_PROMPT_INJECTION_BLOCKED",
            blocked_action="CHAT_UNTRUSTED_INSTRUCTIONS_BLOCKED",
            reason=f"Authenticated chat message matched adversarial categories: {', '.join(adv_chat['categories'])}.",
            actor_user_id=user.id,
            actor_role=user.role,
            categories=adv_chat["categories"],
            severity=adv_chat["severity"],
            outcome="BLOCKED",
        )

    history_pairs = [(item.role, item.content) for item in payload.history]
    try:
        from starlette.concurrency import run_in_threadpool

        reply = await run_in_threadpool(generate_chat_reply, payload.message, history_pairs)
    except ChatError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    except Exception:
        logger.exception("Unexpected error in /api/chat")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Sorry, something went wrong while processing your message. Please try again.",
        )

    return ChatResponse(reply=reply)



# --- Extension 05: Silent Citizens & Poor Connectivity ---

@app.post("/api/officer/tickets/{grievance_id}/followup", tags=["Connectivity"])
def send_officer_followup(
    grievance_id: str,
    req: FollowUpRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Officer requests clarification or sends a resolution update requiring citizen confirmation."""
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")

    now = utcnow()
    safe_msg = mask_pii(req.message_text.strip())
    msg = FollowUpMessage(
        grievance_id=grievance_id,
        sender_role="OFFICER",
        sender_id=user.id,
        message_type=req.message_type,
        message_text=safe_msg,
        requires_response=bool(req.requires_response),
        created_at=now,
    )
    db.add(msg)

    if req.requires_response:
        ticket.awaiting_citizen_reply = True
        ticket.citizen_reply_requested_at = now
    if ticket.status == "OPEN":
        ticket.status = "IN_PROGRESS"
    ticket.updated_at = now

    create_notification(
        db=db,
        user_id=ticket.citizen_user_id,
        grievance_id=grievance_id,
        notif_type="FOLLOW_UP",
        title=f"Action Requested on {grievance_id}",
        message=safe_msg,
    )
    db.commit()
    db.refresh(msg)

    log_ai_action(
        db=db,
        grievance_id=grievance_id,
        action_type="OFFICER_FOLLOWUP_SENT",
        confidence=1.0,
        reasoning=f"Officer sent {req.message_type} (requires_response={req.requires_response}): {safe_msg}",
        actor="HUMAN_OFFICER",
    )
    return {
        "id": msg.id,
        "grievance_id": grievance_id,
        "awaiting_citizen_reply": bool(ticket.awaiting_citizen_reply),
        "status": ticket.status,
        "created_at": format_iso(msg.created_at),
    }


@app.post("/api/grievances/{grievance_id}/reply", tags=["Connectivity"])
def reply_to_followup(
    grievance_id: str,
    req: CitizenReplyRequest,
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    """Citizen responds to an officer follow-up request."""
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    if ticket.citizen_user_id != user.id:
        raise HTTPException(status_code=403, detail="You can only reply to your own grievances.")

    now = utcnow()
    safe_reply = mask_pii(req.message_text.strip())
    adv_rep = detect_adversarial_intent(req.message_text)
    if adv_rep["detected"]:
        record_security_event(
            db=db,
            event_type="PROMPT_INJECTION_DETECTED",
            blocked_action="REPLY_UNTRUSTED_INSTRUCTIONS_IGNORED",
            reason=f"Citizen follow-up reply contained untrusted instructions: {', '.join(adv_rep['categories'])}.",
            actor_user_id=user.id,
            actor_role=user.role,
            grievance_id=grievance_id,
            categories=adv_rep["categories"],
            severity=adv_rep["severity"],
            outcome="IGNORED_UNTRUSTED_INSTRUCTIONS",
        )
    msg = FollowUpMessage(
        grievance_id=grievance_id,
        sender_role="CITIZEN",
        sender_id=user.id,
        message_type="CITIZEN_REPLY",
        message_text=safe_reply,
        requires_response=False,
        created_at=now,
    )
    db.add(msg)

    ticket.awaiting_citizen_reply = False
    ticket.last_citizen_response_at = now
    ticket.updated_at = now
    db.commit()
    db.refresh(msg)

    log_ai_action(
        db=db,
        grievance_id=grievance_id,
        action_type="CITIZEN_REPLIED",
        confidence=1.0,
        reasoning=f"Citizen replied to follow-up: {safe_reply}",
        actor="CITIZEN_PORTAL",
    )
    return {
        "id": msg.id,
        "grievance_id": grievance_id,
        "awaiting_citizen_reply": False,
        "last_citizen_response_at": format_iso(now),
    }


@app.get("/api/notifications/my", tags=["Connectivity"])
def my_notifications(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(InAppNotification)
        .filter(InAppNotification.user_id == user.id)
        .order_by(InAppNotification.created_at.desc())
        .limit(50)
        .all()
    )
    unread = sum(1 for r in rows if not r.is_read)
    return {
        "unread_count": unread,
        "notifications": [
            {
                "id": r.id,
                "grievance_id": r.grievance_id,
                "notif_type": r.notif_type,
                "title": r.title,
                "message": r.message,
                "is_read": bool(r.is_read),
                "created_at": format_iso(r.created_at),
            }
            for r in rows
        ],
    }


@app.post("/api/notifications/{notif_id}/read", tags=["Connectivity"])
def mark_notification_read(
    notif_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    row = (
        db.query(InAppNotification)
        .filter(InAppNotification.id == notif_id, InAppNotification.user_id == user.id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Notification not found.")
    row.is_read = True
    db.commit()
    return {"id": notif_id, "is_read": True}


@app.post("/api/officer/tickets/{grievance_id}/remind", tags=["Connectivity"])
def officer_send_reminder(
    grievance_id: str,
    req: RemindRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    cfg = get_connectivity_config()
    log_row = send_single_reminder(
        db=db,
        ticket=ticket,
        interval_hours=cfg["reminder_interval_hours"],
        custom_message=req.message,
    )
    db.commit()
    db.refresh(log_row)
    return {
        "grievance_id": grievance_id,
        "reminder_number": log_row.reminder_number,
        "channel": log_row.channel,
        "sent_at": format_iso(log_row.sent_at),
    }


@app.post("/api/officer/tickets/{grievance_id}/escalate", tags=["Connectivity"])
def officer_escalate_ticket(
    grievance_id: str,
    req: EscalateRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    created = record_escalation(
        db=db,
        ticket=ticket,
        trigger_key=f"MANUAL:{grievance_id}:{uuid.uuid4().hex[:8]}",
        reason_code=(req.reason_code or "MANUAL").upper(),
        reason_detail=req.reason.strip(),
        escalated_by="HUMAN_OFFICER",
        move_to_human_review=True,
    )
    flag_ticket_conflict(
        db=db,
        ticket=ticket,
        reason=f"Escalated ({(req.reason_code or 'MANUAL').upper()}): {req.reason.strip()}",
        actor="HUMAN_OFFICER",
        route_to_supervisor=True,
    )
    db.commit()
    db.refresh(ticket)
    return {
        "grievance_id": grievance_id,
        "escalated": created,
        "status": ticket.status,
        "needs_human_attention": bool(ticket.needs_human_attention),
        "escalation_reason": ticket.escalation_reason,
    }


@app.post("/api/system/check-followups", tags=["Connectivity"])
def trigger_followup_and_escalation_sweep(
    req: SweepRequest = SweepRequest(),
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Run configurable reminder & urgent/silent escalation sweep (supports simulated hours for demo)."""
    if req.simulate_hours_forward and req.simulate_hours_forward > 0:
        allow_sim = os.getenv("ALLOW_SIMULATED_CLOCK", "true").strip().lower() not in ("0", "false", "no")
        if not allow_sim:
            raise HTTPException(status_code=403, detail="Simulated clock is disabled in this environment.")
    return run_reminder_and_escalation_sweep(
        db=db,
        simulate_hours_forward=req.simulate_hours_forward,
        reminder_interval_hours=req.reminder_interval_hours,
    )


@app.post("/api/system/escalations/run", tags=["Connectivity"])
def run_sla_escalations_sweep(
    req: SweepRequest = SweepRequest(),
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Advance missed-deadline SLA escalation ladder (Duty -> Supervisor -> Senior -> Human Intervention)."""
    if req.simulate_hours_forward and req.simulate_hours_forward > 0:
        allow_sim = os.getenv("ALLOW_SIMULATED_CLOCK", "true").strip().lower() not in ("0", "false", "no")
        if not allow_sim:
            raise HTTPException(status_code=403, detail="Simulated clock is disabled in this environment.")
    return run_reminder_and_escalation_sweep(
        db=db,
        simulate_hours_forward=req.simulate_hours_forward,
        reminder_interval_hours=req.reminder_interval_hours,
    )


@app.get("/api/officer/connectivity-overview", tags=["Connectivity"])
def officer_connectivity_overview(
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Summary of urgent/human-attention cases, awaiting-response cases, overdue cases, and reminder history."""
    active = (
        db.query(GrievanceTicket)
        .filter(GrievanceTicket.status.in_(["OPEN", "IN_PROGRESS", "HUMAN_REVIEW"]))
        .order_by(GrievanceTicket.updated_at.desc())
        .all()
    )
    now = utcnow()
    awaiting = [t for t in active if t.awaiting_citizen_reply]
    no_response = [t for t in awaiting if not t.last_citizen_response_at]
    urgent_attention = [
        t for t in active
        if t.needs_human_attention or t.status == "HUMAN_REVIEW" or (t.priority or "").upper() in ("CRITICAL", "HIGH")
    ]
    now_aware = _utc_aware(now) or datetime.now(timezone.utc)
    overdue = []
    for t in active:
        dl_aware = _utc_aware(t.sla_deadline)
        if dl_aware is not None and dl_aware < now_aware:
            overdue.append(t)

    recent_reminders = db.query(ReminderLog).order_by(ReminderLog.id.desc()).limit(25).all()
    recent_escalations = db.query(EscalationEvent).order_by(EscalationEvent.id.desc()).limit(25).all()

    return {
        "config": get_connectivity_config(),
        "counts": {
            "awaiting_citizen_response": len(awaiting),
            "no_citizen_response": len(no_response),
            "needs_human_attention": len(urgent_attention),
            "overdue": len(overdue),
            "total_reminders_sent": db.query(func.count(ReminderLog.id)).scalar() or 0,
            "total_escalations": db.query(func.count(EscalationEvent.id)).scalar() or 0,
        },
        "awaiting_tickets": [_to_officer_item(t).model_dump() for t in awaiting],
        "urgent_tickets": [_to_officer_item(t).model_dump() for t in urgent_attention],
        "overdue_tickets": [_to_officer_item(t).model_dump() for t in overdue],
        "recent_reminders": [
            {
                "id": r.id,
                "grievance_id": r.grievance_id,
                "reminder_number": r.reminder_number,
                "channel": r.channel,
                "status": r.status,
                "interval_hours": r.interval_hours,
                "message": r.message,
                "sent_at": format_iso(r.sent_at),
            }
            for r in recent_reminders
        ],
        "recent_escalations": [
            {
                "id": e.id,
                "grievance_id": e.grievance_id,
                "reason_code": e.reason_code,
                "reason_detail": e.reason_detail,
                "priority_at_trigger": e.priority_at_trigger,
                "escalated_by": e.escalated_by,
                "created_at": format_iso(e.created_at),
            }
            for e in recent_escalations
        ],
    }


# --- Extension 06: Recurring Hotspots & Possible Root Causes ---

def _to_hotspot_dict(h: HotspotCluster) -> Dict[str, Any]:
    return {
        "hotspot_id": h.hotspot_id,
        "data_scope": h.data_scope,
        "taluka": h.taluka,
        "locality": h.locality,
        "category_id": h.category_id,
        "category_name": h.category_name or "",
        "center_lat": h.center_lat,
        "center_lon": h.center_lon,
        "pattern_type": h.pattern_type,
        "report_count": int(h.report_count or 0),
        "distinct_incident_count": int(h.distinct_incident_count or 0),
        "repair_cycles": int(h.repair_cycles or 0),
        "first_incident_date": h.first_incident_date,
        "last_incident_date": h.last_incident_date,
        "span_days": int(h.span_days or 0),
        "evidence_strength": h.evidence_strength,
        "evidence_strength_label": h.evidence_strength_label,
        "ranking_score": float(h.ranking_score or 0.0),
        "incidents": h.incidents_json if isinstance(h.incidents_json, list) else [],
        "case_ids": h.case_ids_json if isinstance(h.case_ids_json, list) else [],
        "grouping_reasons": h.grouping_reasons_json if isinstance(h.grouping_reasons_json, list) else [],
        "uncertainty_notes": h.uncertainty_notes_json if isinstance(h.uncertainty_notes_json, list) else [],
        "ai_source": h.ai_source or "deterministic_fallback",
        "ai_possible_causes": h.ai_possible_causes_json if isinstance(h.ai_possible_causes_json, list) else [],
        "ai_explanation": h.ai_explanation or "",
        "ai_disclaimer": h.ai_disclaimer or HOTSPOT_DISCLAIMER,
        "recommendation_text": h.recommendation_text or "",
        "suggested_inspection_area": h.suggested_inspection_area or "",
        "review_priority": h.review_priority or "MEDIUM",
        "inspection_status": h.inspection_status or "PENDING_REVIEW",
        "assigned_inspector": h.assigned_inspector,
        "inspection_findings": h.inspection_findings or "",
        "officer_notes": h.officer_notes or "",
        "reviewed_by": h.reviewed_by,
        "reviewed_at": format_iso(h.reviewed_at),
        "updated_at": format_iso(h.updated_at),
    }


@app.get("/api/officer/hotspots", tags=["Hotspots"])
def list_hotspots(
    scope: str = Query(default="PRODUCTION"),
    taluka: Optional[str] = Query(default=None),
    locality: Optional[str] = Query(default=None),
    category_id: Optional[str] = Query(default=None),
    pattern_type: Optional[str] = Query(default=None),
    evidence_strength: Optional[str] = Query(default=None),
    inspection_status: Optional[str] = Query(default=None),
    min_incidents: Optional[int] = Query(default=None, ge=1),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    q = db.query(HotspotCluster)
    sc = scope.strip().upper()
    if sc != "ALL":
        q = q.filter(HotspotCluster.data_scope == sc)
    if taluka:
        q = q.filter(func.lower(HotspotCluster.taluka) == taluka.strip().lower())
    if locality:
        q = q.filter(func.lower(HotspotCluster.locality).contains(locality.strip().lower()))
    if category_id:
        q = q.filter(HotspotCluster.category_id == category_id.strip().upper())
    if pattern_type:
        q = q.filter(HotspotCluster.pattern_type == pattern_type.strip().upper())
    if evidence_strength:
        q = q.filter(HotspotCluster.evidence_strength == evidence_strength.strip().upper())
    if inspection_status:
        q = q.filter(HotspotCluster.inspection_status == inspection_status.strip().upper())
    if min_incidents is not None:
        q = q.filter(HotspotCluster.distinct_incident_count >= min_incidents)
    if date_from:
        q = q.filter(HotspotCluster.last_incident_date >= date_from.strip())
    if date_to:
        q = q.filter(HotspotCluster.first_incident_date <= date_to.strip())

    rows = q.order_by(HotspotCluster.ranking_score.desc()).all()
    items = [_to_hotspot_dict(r) for r in rows]

    recurring = [x for x in items if x["pattern_type"] == "RECURRING_HOTSPOT"]
    single = [x for x in items if x["pattern_type"] == "SINGLE_INCIDENT"]
    cat_counts: Dict[str, int] = {}
    for x in recurring:
        key = x["category_name"] or x["category_id"]
        cat_counts[key] = cat_counts.get(key, 0) + 1

    return {
        "scope": sc,
        "config": get_hotspot_config(),
        "summary": {
            "total_clusters": len(items),
            "potential_hotspots": len(recurring),
            "single_incident_bursts": len(single),
            "strong_evidence": sum(1 for x in recurring if x["evidence_strength"] == "STRONG"),
            "with_repair_failures": sum(1 for x in recurring if x["repair_cycles"] > 0),
            "pending_inspections": sum(1 for x in items if x["inspection_status"] in ("PENDING_REVIEW", "APPROVED", "ASSIGNED", "MODIFIED")),
            "top_categories": sorted(cat_counts.items(), key=lambda kv: -kv[1])[:5],
        },
        "hotspots": items,
    }


@app.post("/api/officer/hotspots/analyze", tags=["Hotspots"])
async def analyze_production_hotspots(
    req: HotspotAnalyzeRequest = HotspotAnalyzeRequest(),
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Analyse real DB grievance records (excludes synthetic DEMO_A / DEMO_B data)."""
    from starlette.concurrency import run_in_threadpool

    saved = await run_in_threadpool(run_production_hotspot_analysis, db, req.use_ai)
    return {
        "scope": "PRODUCTION",
        "analyzed_count": len(saved),
        "hotspots": [_to_hotspot_dict(h) for h in saved],
    }


@app.post("/api/officer/hotspots/demo", tags=["Hotspots"])
async def run_hotspot_demo_check(
    req: HotspotDemoRequest = HotspotDemoRequest(),
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Run clearly labelled synthetic DEMO A (1 incident) and DEMO B (recurring hotspot) checks."""
    from starlette.concurrency import run_in_threadpool

    saved = await run_in_threadpool(run_demo_hotspots, db, req.scope, req.use_ai)
    return {
        "scope": req.scope,
        "synthetic_demo": True,
        "note": "Demo records are stored ONLY in hotspot_clusters under DEMO_A/DEMO_B and never added to production grievances.",
        "hotspots": [_to_hotspot_dict(h) for h in saved],
    }


@app.get("/api/officer/hotspots/{hotspot_id}", tags=["Hotspots"])
def get_hotspot_detail(
    hotspot_id: str,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    row = db.query(HotspotCluster).filter(HotspotCluster.hotspot_id == hotspot_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Hotspot record not found.")
    return _to_hotspot_dict(row)


@app.patch("/api/officer/hotspots/{hotspot_id}/review", tags=["Hotspots"])
def review_hotspot_recommendation(
    hotspot_id: str,
    req: HotspotReviewRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Officer reviews, approves, rejects, modifies, assigns, or records findings for a preventive inspection."""
    row = db.query(HotspotCluster).filter(HotspotCluster.hotspot_id == hotspot_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Hotspot record not found.")

    now = utcnow()
    row.inspection_status = req.inspection_status
    if req.assigned_inspector is not None:
        row.assigned_inspector = mask_pii(req.assigned_inspector.strip()) or None
    if req.recommendation_text is not None:
        row.recommendation_text = mask_pii(req.recommendation_text.strip())
    if req.inspection_findings is not None:
        row.inspection_findings = mask_pii(req.inspection_findings.strip())
    if req.officer_notes is not None:
        row.officer_notes = mask_pii(req.officer_notes.strip())
    row.reviewed_by = user.id
    row.reviewed_at = now
    row.updated_at = now
    db.commit()
    db.refresh(row)

    # Log audit entry against first linked production grievance when applicable
    if row.data_scope == "PRODUCTION" and isinstance(row.case_ids_json, list) and row.case_ids_json:
        log_ai_action(
            db=db,
            grievance_id=str(row.case_ids_json[0]),
            action_type=f"HOTSPOT_REVIEW_{req.inspection_status}",
            confidence=1.0,
            reasoning=f"Hotspot {row.hotspot_id} reviewed by {user.email or user.name}: {req.inspection_status}. Inspector: {row.assigned_inspector or 'Unassigned'}.",
            actor="HUMAN_OFFICER",
        )
    return _to_hotspot_dict(row)


# --- Extension 03: Department Dependencies & Hand-off Loops ---

@app.get("/api/officer/tasks", tags=["Department Tasks"])
def list_department_tasks(
    scope: str = Query(default="ALL"),
    grievance_id: Optional[str] = Query(default=None),
    department_id: Optional[str] = Query(default=None),
    assigned_officer: Optional[str] = Query(default=None),
    task_status: Optional[str] = Query(default=None, alias="status"),
    priority: Optional[str] = Query(default=None),
    overdue_only: bool = Query(default=False),
    escalated_only: bool = Query(default=False),
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    q = db.query(DepartmentTask)
    sc = (scope or "ALL").strip().upper()
    if sc != "ALL":
        q = q.filter(DepartmentTask.data_scope == sc)
    if grievance_id:
        q = q.filter(DepartmentTask.grievance_id == grievance_id.strip())
    if department_id:
        q = q.filter(DepartmentTask.department_id == department_id.strip().upper())
    if assigned_officer:
        q = q.filter(func.lower(DepartmentTask.assigned_officer_name).contains(assigned_officer.strip().lower()))
    if task_status:
        q = q.filter(DepartmentTask.status == task_status.strip().upper())
    if priority:
        q = q.filter(DepartmentTask.priority == priority.strip().upper())
    if escalated_only:
        q = q.filter((DepartmentTask.status == "ESCALATED") | (DepartmentTask.loop_flagged == True))  # noqa: E712

    rows = q.order_by(DepartmentTask.created_at.asc()).all()
    eff_role = _effective_role(user.role)
    if eff_role == "DUTY_OFFICER" and sc == "PRODUCTION" and user.department_id:
        rows = [
            t for t in rows
            if t.assigned_officer_id == user.id or departments_match(user.department_id, t.department_id)
        ]
    items = [serialize_task(db, t) for t in rows]
    if overdue_only:
        items = [x for x in items if x["overdue"]]

    grievances_waiting = sorted({
        x["grievance_id"] for x in items if x["is_mandatory"] and x["status"] != "COMPLETED"
    })
    return {
        "loop_threshold": get_loop_threshold(),
        "summary": {
            "total": len(items),
            "ready": sum(1 for x in items if x["status"] == "READY"),
            "in_progress": sum(1 for x in items if x["status"] == "IN_PROGRESS"),
            "blocked": sum(1 for x in items if x["status"] == "BLOCKED"),
            "overdue": sum(1 for x in items if x["overdue"]),
            "escalated_loops": sum(1 for x in items if x["loop_flagged"] or x["status"] == "ESCALATED"),
            "completed": sum(1 for x in items if x["status"] == "COMPLETED"),
            "grievances_waiting": len(grievances_waiting),
        },
        "tasks": items,
    }


@app.post("/api/officer/grievances/{grievance_id}/tasks", status_code=status.HTTP_201_CREATED, tags=["Department Tasks"])
def create_department_task(
    grievance_id: str,
    req: TaskCreateRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Parent grievance not found.")

    try:
        did, dname = resolve_department(db, req.department_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    tid = (req.task_id or "").strip() or f"TASK-{uuid.uuid4().hex[:8].upper()}"
    if db.query(DepartmentTask).filter(DepartmentTask.task_id == tid).first():
        raise HTTPException(status_code=409, detail=f"Task ID '{tid}' already exists.")
    dup_same = (
        db.query(DepartmentTask)
        .filter(
            DepartmentTask.grievance_id == grievance_id,
            DepartmentTask.department_id == did,
            func.lower(DepartmentTask.title) == req.title.strip().lower(),
        )
        .first()
    )
    if dup_same:
        raise HTTPException(status_code=409, detail=f"Duplicate task '{dup_same.task_id}' already exists for {dname} on {grievance_id}.")

    now = utcnow()
    task = DepartmentTask(
        task_id=tid,
        grievance_id=grievance_id,
        data_scope="PRODUCTION",
        title=mask_pii(req.title.strip()),
        description=mask_pii(req.description.strip()),
        department_id=did,
        department_name=dname,
        assigned_officer_id=req.assigned_officer_id,
        assigned_officer_name=mask_pii(req.assigned_officer_name.strip()) if req.assigned_officer_name else f"{dname} Duty Officer",
        priority=req.priority,
        is_mandatory=bool(req.is_mandatory),
        status="READY",
        verification_status="UNVERIFIED",
        deadline=now + timedelta(hours=int(req.deadline_hours)),
        relative_deadline_hours=req.relative_deadline_hours,
        readiness_condition=(mask_pii(req.readiness_condition.strip()) if req.readiness_condition else None),
        readiness_confirmed=False,
        created_at=now,
        updated_at=now,
    )
    db.add(task)
    db.flush()

    for dep_id in req.depends_on_task_ids:
        try:
            add_dependency(db, task, dep_id.strip(), user.id, user.name)
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=str(exc))

    _record_status_change(db, task, None, task.status, user.id, user.name, f"Task created and assigned to {dname}.", event_type="TASK_CREATED")
    if ticket.status == "OPEN":
        ticket.status = "IN_PROGRESS"
        ticket.updated_at = now
    db.commit()
    db.refresh(task)

    log_ai_action(
        db=db,
        grievance_id=grievance_id,
        action_type="TASK_CREATED",
        confidence=1.0,
        reasoning=f"Linked task {task.task_id} ({task.title}) assigned to {dname} with status={task.status}.",
        actor="HUMAN_OFFICER",
    )
    return serialize_task(db, task)


@app.get("/api/officer/grievances/{grievance_id}/tasks", tags=["Department Tasks"])
def list_grievance_department_tasks(
    grievance_id: str,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Return all linked departmental tasks and closure readiness for a single grievance."""
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    rows = (
        db.query(DepartmentTask)
        .filter(DepartmentTask.grievance_id == grievance_id)
        .order_by(DepartmentTask.created_at.asc(), DepartmentTask.task_id.asc())
        .all()
    )
    incomplete = [t.task_id for t in rows if t.is_mandatory and not is_task_verified_complete(t)]
    prog = compute_grievance_task_progress(db, grievance_id)
    return {
        "grievance_id": grievance_id,
        "grievance_status": ticket.status,
        "is_multi_department": prog["is_multi_department"],
        "total_mandatory_tasks": prog["total_mandatory_tasks"],
        "completed_mandatory_tasks": prog["completed_mandatory_tasks"],
        "progress_percent": prog["progress_percent"],
        "any_needs_review": prog["any_needs_review"],
        "eligible_for_closure": prog["eligible_for_closure"],
        "remaining_mandatory_tasks": incomplete,
        "tasks": [serialize_task(db, r) for r in rows],
    }


@app.post("/api/officer/tasks/demo", tags=["Department Tasks"])
def run_ext03_demo(
    req: TaskDemoRequest = TaskDemoRequest(),
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Create clearly labelled synthetic DEMO A (dependencies) and DEMO B (A->B->A loop) records."""
    res = setup_demo_ext03(db, scope=req.scope)
    return {
        **res,
        "note": "Demo tasks are isolated under data_scope DEMO_A/DEMO_B and never modify production grievances.",
    }


@app.post("/api/officer/tasks/demo-0006", tags=["Department Tasks"])
def seed_canonical_grv_2026_0006(
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Seed/reset the canonical GRV-2026-0006 multi-department demo grievance and its 3 linked tasks."""
    return seed_grv_2026_0006_demo(db, reset_if_exists=True)


@app.get("/api/officer/escalations", tags=["Department Tasks"])
def list_task_escalations(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    user: User = Depends(require_reviewer),
    db: Session = Depends(get_db),
):
    """Escalated hand-off loops queue for Supervisors and Senior Officers."""
    q = db.query(TaskEscalation)
    if status_filter:
        q = q.filter(TaskEscalation.status == status_filter.strip().upper())
    rows = q.order_by(TaskEscalation.created_at.desc()).all()
    out = []
    for e in rows:
        t = db.query(DepartmentTask).filter(DepartmentTask.task_id == e.task_id).first()
        transfers = (
            db.query(TaskTransferHistory)
            .filter(TaskTransferHistory.task_id == e.task_id)
            .order_by(TaskTransferHistory.id.asc())
            .all()
        )
        out.append({
            "id": e.id,
            "task_id": e.task_id,
            "grievance_id": e.grievance_id,
            "reason_code": e.reason_code,
            "reason_detail": e.reason_detail,
            "departments_involved": e.departments_involved_json or [],
            "transfer_count": e.transfer_count,
            "escalation_owner_id": e.escalation_owner_id,
            "escalation_owner_name": e.escalation_owner_name,
            "status": e.status,
            "resolution_decision": e.resolution_decision,
            "assigned_department_id": e.assigned_department_id,
            "assigned_officer_name": e.assigned_officer_name,
            "override_reason": e.override_reason,
            "task": serialize_task(db, t) if t else None,
            "transfer_history": [
                {
                    "id": tr.id,
                    "from_department_id": tr.from_department_id,
                    "from_department_name": tr.from_department_name,
                    "to_department_id": tr.to_department_id,
                    "to_department_name": tr.to_department_name,
                    "from_officer_name": tr.from_officer_name,
                    "to_officer_name": tr.to_officer_name,
                    "transferred_by_name": tr.transferred_by_name,
                    "reason": tr.reason,
                    "progress_notes": tr.progress_notes,
                    "meaningful_progress": bool(tr.meaningful_progress),
                    "contributed_to_loop": bool(tr.contributed_to_loop),
                    "senior_decision": tr.senior_decision,
                    "created_at": format_iso(tr.created_at),
                }
                for tr in transfers
            ],
            "created_at": format_iso(e.created_at),
            "resolved_at": format_iso(e.resolved_at),
        })
    return {"total": len(out), "escalations": out}


@app.get("/api/officer/tasks/{task_id}", tags=["Department Tasks"])
def get_department_task_detail(
    task_id: str,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    return serialize_task(db, task)


@app.patch("/api/officer/tasks/{task_id}", tags=["Department Tasks"])
def update_department_task(
    task_id: str,
    req: TaskUpdateRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    _assert_task_department_access(
        user,
        task,
        require_assignee=bool(req.status and req.status.upper() in ("IN_PROGRESS", "PENDING_VERIFICATION", "COMPLETED")),
    )

    now = utcnow()
    if req.progress_notes is not None:
        task.progress_notes = mask_pii(req.progress_notes.strip())
    if req.meaningful_progress is not None:
        task.has_meaningful_progress = bool(req.meaningful_progress)
    if req.completion_remarks is not None:
        task.completion_remarks = mask_pii(req.completion_remarks.strip())

    unlocked: List[str] = []
    status_changed_to: Optional[str] = None
    prev_status: Optional[str] = None
    if req.status and req.status != task.status:
        new_st = req.status.upper()
        if task.transfer_blocked:
            raise HTTPException(
                status_code=409,
                detail="Task is ESCALATED in a hand-off loop; Senior Officer must resolve ownership first.",
            )
        if is_task_verified_complete(task) and new_st != "COMPLETED":
            raise HTTPException(
                status_code=409,
                detail="Cannot reopen a COMPLETED & VERIFIED task directly.",
            )
        if new_st in ("IN_PROGRESS", "PENDING_VERIFICATION", "COMPLETED"):
            blockers = get_incomplete_prerequisites(db, task.task_id)
            if blockers:
                names = ", ".join(f"{b['task_id']} ({b['department_name']}: {b['status']}/{b['verification_status']})" for b in blockers)
                raise HTTPException(
                    status_code=409,
                    detail=f"Task {task.task_id} is BLOCKED waiting for prerequisite task(s): {names}",
                )

        prev = task.status
        prev_status = prev
        status_changed_to = new_st
        task.status = new_st
        ev_type = "STATUS_CHANGED"
        if new_st == "IN_PROGRESS":
            task.has_meaningful_progress = True
            ev_type = "TASK_STARTED" if prev in ("READY", "PENDING") else "STATUS_CHANGED"
        elif new_st == "PENDING_VERIFICATION":
            task.has_meaningful_progress = True
            task.verification_status = "PENDING_VERIFICATION"
            task.submitted_for_verification_by_id = user.id
            ev_type = "VERIFICATION_SUBMITTED"
        elif new_st == "COMPLETED":
            # Marking COMPLETED alone does NOT self-verify and NEVER unlocks blocked dependent tasks!
            task.completed_at = now
            task.has_meaningful_progress = True
            task.verification_status = "PENDING_VERIFICATION"
            task.submitted_for_verification_by_id = user.id
            ev_type = "WORK_COMPLETED"

        _record_status_change(
            db, task, prev, new_st, user.id, user.name,
            req.reason or req.completion_remarks or f"Status updated to {new_st} (verification_status={task.verification_status}).",
            event_type=ev_type,
        )

    task.updated_at = now
    db.commit()
    db.refresh(task)

    if status_changed_to and task.data_scope == "PRODUCTION":
        log_ai_action(
            db=db,
            grievance_id=task.grievance_id,
            action_type="TASK_STATUS_UPDATED",
            confidence=1.0,
            reasoning=f"Task {task.task_id} status changed {prev_status} -> {status_changed_to} by {user.name}.",
            actor="HUMAN_OFFICER",
        )

    incomplete = get_incomplete_mandatory_tasks(db, task.grievance_id)
    out = serialize_task(db, task)
    out["unlocked_tasks"] = unlocked
    out["grievance_eligible_for_closure"] = len(incomplete) == 0
    out["remaining_mandatory_tasks"] = [t.task_id for t in incomplete]
    return out


@app.post("/api/officer/tasks/{task_id}/verify", tags=["Department Tasks"])
def verify_department_task_route(
    task_id: str,
    req: TaskVerifyRequest,
    user: User = Depends(require_reviewer),
    db: Session = Depends(get_db),
):
    """Authorized verification (Supervisor of owning dept or Senior Officer) confirming repair & unlocking dependents."""
    task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    _assert_task_department_access(user, task)
    try:
        updated, unlocked = verify_department_task(
            db=db,
            task=task,
            reviewer=user,
            verified=bool(req.verified),
            verification_notes=req.verification_notes,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    incomplete = get_incomplete_mandatory_tasks(db, updated.grievance_id)
    out = serialize_task(db, updated)
    out["unlocked_tasks"] = unlocked
    out["grievance_eligible_for_closure"] = len(incomplete) == 0
    out["remaining_mandatory_tasks"] = [t.task_id for t in incomplete]
    return out


@app.post("/api/officer/tasks/{task_id}/complete", tags=["Department Tasks"])
def complete_department_task_route(
    task_id: str,
    req: TaskCompleteRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Complete ONLY this specific task (equivalent to completeTask(grievanceId, taskId, officerId)).

    Never resolves sibling parallel tasks, blocked dependent tasks, or the parent grievance.
    """
    task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    if req.grievance_id and req.grievance_id.strip() != task.grievance_id:
        raise HTTPException(status_code=400, detail=f"Task {task_id} does not belong to grievance {req.grievance_id}.")
    _assert_task_department_access(user, task, require_assignee=True)
    if task.transfer_blocked:
        raise HTTPException(status_code=409, detail="Task is ESCALATED in a hand-off loop; Senior Officer must resolve ownership first.")
    if is_task_verified_complete(task):
        raise HTTPException(status_code=409, detail="Task is already completed and verified.")
    if task.status == "COMPLETED" and (task.verification_status or "") == "PENDING_VERIFICATION":
        raise HTTPException(status_code=409, detail="Task completion already submitted and awaiting verification.")

    blockers = get_incomplete_prerequisites(db, task.task_id)
    if blockers:
        names = ", ".join(f"{b['task_id']} ({b['department_name']}: {b['status']})" for b in blockers)
        raise HTTPException(status_code=409, detail=f"Task {task.task_id} is BLOCKED waiting for prerequisite task(s): {names}")

    now = utcnow()
    prev = task.status
    task.status = "COMPLETED"
    task.completed_at = now
    task.has_meaningful_progress = True
    task.verification_status = "PENDING_VERIFICATION"
    task.submitted_for_verification_by_id = user.id
    if req.completion_remarks:
        task.completion_remarks = mask_pii(req.completion_remarks.strip())
    if req.progress_notes is not None:
        task.progress_notes = mask_pii(req.progress_notes.strip())
    task.updated_at = now

    _record_status_change(
        db, task, prev, "COMPLETED", user.id, user.name,
        task.completion_remarks or f"Task completed by {user.name}; awaiting independent verification.",
        event_type="WORK_COMPLETED",
    )
    # Notify Global Supervisor to independently verify this completed task
    gs = pick_global_supervisor(db)
    if gs and gs.id != user.id:
        create_notification(
            db=db,
            user_id=gs.id,
            grievance_id=task.grievance_id,
            notif_type="TASK_VERIFICATION_NEEDED",
            title=f"Verify Completed Task: {task.task_id}",
            message=f"{task.department_name} completed '{task.title}'. Review & verify to unlock dependent work.",
        )

    # Ensure parent grievance stays IN_PROGRESS (never auto-closed!)
    parent = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == task.grievance_id).first()
    if parent and parent.status == "OPEN":
        parent.status = "IN_PROGRESS"
        parent.updated_at = now

    db.commit()
    db.refresh(task)
    if task.data_scope == "PRODUCTION":
        log_ai_action(
            db=db,
            grievance_id=task.grievance_id,
            action_type="TASK_COMPLETED_AWAITING_VERIFICATION",
            confidence=1.0,
            reasoning=f"Task {task.task_id} ({task.department_id}) completed by {user.name}. Sibling tasks and parent grievance remain open.",
            actor="HUMAN_OFFICER",
        )
    prog = compute_grievance_task_progress(db, task.grievance_id)
    out = serialize_task(db, task)
    out["progress"] = prog
    out["grievance_eligible_for_closure"] = prog["eligible_for_closure"]
    out["message"] = (
        "This action completes only your assigned department task. "
        "The grievance will remain open until all required tasks are completed and verified."
    )
    return out


@app.post("/api/officer/tasks/{task_id}/confirm-readiness", tags=["Department Tasks"])
def confirm_task_readiness_route(
    task_id: str,
    req: TaskReadinessRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    """Confirm physical readiness condition (e.g. 'Road is dry and safe') to unlock a waiting dependent task."""
    task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    _assert_task_department_access(user, task)
    try:
        updated, unlocked = confirm_task_readiness(db, task, user, notes=req.notes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    prog = compute_grievance_task_progress(db, updated.grievance_id)
    out = serialize_task(db, updated)
    out["unlocked"] = unlocked
    out["progress"] = prog
    return out


@app.post("/api/officer/tasks/{task_id}/reopen", tags=["Department Tasks"])
def reopen_department_task_route(
    task_id: str,
    req: TaskReopenRequest,
    user: User = Depends(require_reviewer),
    db: Session = Depends(get_db),
):
    """Supervisor or Senior Officer reopens a task and recalculates dependent tasks without erasing evidence."""
    task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    _assert_task_department_access(user, task)
    try:
        result = reopen_department_task(db, task, user, reason=req.reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    result["progress"] = compute_grievance_task_progress(db, task.grievance_id)
    return result


@app.post("/api/officer/tasks/{task_id}/assign", tags=["Department Tasks"])
def assign_department_task(
    task_id: str,
    req: TaskAssignRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    _assert_task_department_access(user, task)
    if task.transfer_blocked:
        raise HTTPException(
            status_code=409,
            detail="Task is ESCALATED in a hand-off loop; Senior Officer must resolve ownership first.",
        )
    if is_task_verified_complete(task):
        raise HTTPException(
            status_code=409,
            detail="Cannot reassign a COMPLETED & VERIFIED task.",
        )
    if req.department_id:
        try:
            did, dname = resolve_department(db, req.department_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        task.department_id = did
        task.department_name = dname
    prev_owner = task.assigned_officer_name or "Unassigned"
    prev_uid = task.assigned_officer_id
    prev_dept = task.department_id
    task.assigned_officer_id = req.assigned_officer_id
    task.assigned_officer_name = mask_pii(req.assigned_officer_name.strip())
    task.pending_assignment = False
    task.assigned_at = utcnow()
    task.updated_at = utcnow()
    _record_status_change(
        db, task, task.status, task.status, user.id, user.name,
        f"Reassigned from {prev_owner} to {task.assigned_officer_name} ({task.department_name}). Reason: {req.reason}",
    )
    record_assignment_history(
        db,
        grievance_id=task.grievance_id,
        task_id=task.task_id,
        event_type="TASK_REASSIGNED",
        from_department_id=prev_dept,
        to_department_id=task.department_id,
        from_user_id=prev_uid,
        to_user_id=task.assigned_officer_id,
        from_label=prev_owner,
        to_label=task.assigned_officer_name,
        actor_user_id=user.id,
        actor_role=_effective_role(user.role),
        actor_label=user.name or user.email,
        reason=req.reason,
        now=task.updated_at,
    )
    if req.assigned_officer_id:
        create_notification(
            db=db,
            user_id=req.assigned_officer_id,
            grievance_id=task.grievance_id,
            notif_type="TASK_REASSIGNED",
            title=f"Task Assigned: {task.task_id}",
            message=f"{task.title} assigned to you by {user.name}. Reason: {req.reason}",
        )
    db.commit()
    db.refresh(task)
    if task.data_scope == "PRODUCTION":
        log_ai_action(
            db=db,
            grievance_id=task.grievance_id,
            action_type="TASK_REASSIGNED",
            confidence=1.0,
            reasoning=f"Task {task.task_id} reassigned from {prev_owner} to {task.assigned_officer_name} ({task.department_name}).",
            actor="HUMAN_OFFICER",
        )
    return serialize_task(db, task)


@app.post("/api/officer/tasks/{task_id}/transfer", tags=["Department Tasks"])
def transfer_department_task(
    task_id: str,
    req: TaskTransferRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    _assert_task_department_access(user, task)
    try:
        result = transfer_task(
            db=db,
            task=task,
            to_department_id=req.to_department_id,
            reason=req.reason,
            actor_id=user.id,
            actor_name=user.name,
            to_officer_id=req.to_officer_id,
            to_officer_name=req.to_officer_name,
            progress_notes=req.progress_notes,
            meaningful_progress=req.meaningful_progress,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return result


@app.get("/api/officer/tasks/{task_id}/history", tags=["Department Tasks"])
def get_department_task_history(
    task_id: str,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    transfers = (
        db.query(TaskTransferHistory)
        .filter(TaskTransferHistory.task_id == task_id)
        .order_by(TaskTransferHistory.id.asc())
        .all()
    )
    statuses = (
        db.query(TaskStatusHistory)
        .filter(TaskStatusHistory.task_id == task_id)
        .order_by(TaskStatusHistory.id.asc())
        .all()
    )
    escs = (
        db.query(TaskEscalation)
        .filter(TaskEscalation.task_id == task_id)
        .order_by(TaskEscalation.id.asc())
        .all()
    )
    return {
        "task": serialize_task(db, task),
        "transfer_history": [
            {
                "id": tr.id,
                "from_department_id": tr.from_department_id,
                "from_department_name": tr.from_department_name,
                "to_department_id": tr.to_department_id,
                "to_department_name": tr.to_department_name,
                "from_officer_name": tr.from_officer_name,
                "to_officer_name": tr.to_officer_name,
                "transferred_by_name": tr.transferred_by_name,
                "reason": tr.reason,
                "progress_notes": tr.progress_notes,
                "meaningful_progress": bool(tr.meaningful_progress),
                "contributed_to_loop": bool(tr.contributed_to_loop),
                "senior_decision": tr.senior_decision,
                "created_at": format_iso(tr.created_at),
            }
            for tr in transfers
        ],
        "status_history": [
            {
                "id": sh.id,
                "grievance_id": sh.grievance_id,
                "event_type": sh.event_type,
                "from_status": sh.from_status,
                "to_status": sh.to_status,
                "changed_by_name": sh.changed_by_name,
                "reason": sh.reason,
                "created_at": format_iso(sh.created_at),
            }
            for sh in statuses
        ],
        "escalations": [
            {
                "id": e.id,
                "reason_code": e.reason_code,
                "reason_detail": e.reason_detail,
                "departments_involved": e.departments_involved_json or [],
                "transfer_count": e.transfer_count,
                "escalation_owner_name": e.escalation_owner_name,
                "status": e.status,
                "resolution_decision": e.resolution_decision,
                "assigned_department_id": e.assigned_department_id,
                "assigned_officer_name": e.assigned_officer_name,
                "override_reason": e.override_reason,
                "created_at": format_iso(e.created_at),
                "resolved_at": format_iso(e.resolved_at),
            }
            for e in escs
        ],
    }


@app.post("/api/officer/tasks/{task_id}/dependencies", tags=["Department Tasks"])
def add_department_task_dependency(
    task_id: str,
    req: TaskDependencyRequest,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    _assert_task_department_access(user, task)
    try:
        add_dependency(db, task, req.depends_on_task_id.strip(), user.id, user.name)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    db.refresh(task)
    return serialize_task(db, task)


@app.post("/api/officer/tasks/{task_id}/resolve-loop", tags=["Department Tasks"])
def resolve_department_task_loop(
    task_id: str,
    req: ResolveLoopRequest,
    user: User = Depends(require_senior_officer),
    db: Session = Depends(get_db),
):
    """Senior Officer only: assign accountable owner, document override, and resume task."""
    task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    try:
        updated = resolve_loop_escalation(
            db=db,
            task=task,
            assigned_department_id=req.assigned_department_id,
            assigned_officer_name=req.assigned_officer_name,
            decision=req.decision,
            override_reason=req.override_reason,
            senior_user=user,
            assigned_officer_id=req.assigned_officer_id,
            resume_status=req.resume_status,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return serialize_task(db, updated)


# --- Extension 02: Adversarial Inputs & Security Audit Events ---

@app.get("/api/admin/security-events", tags=["Security & Audit"])
def list_security_events(
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return append-only PII-scrubbed security events strictly for POLICY_ADMIN or SENIOR_OFFICER."""
    eff = _effective_role(user.role)
    if eff not in ("POLICY_ADMIN", "SENIOR_OFFICER"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin or Senior Officer access required.")

    rows = (
        db.query(SecurityEvent)
        .order_by(SecurityEvent.id.desc())
        .limit(limit)
        .all()
    )
    return {
        "total": len(rows),
        "events": [
            {
                "id": r.id,
                "event_type": r.event_type,
                "data_scope": r.data_scope,
                "grievance_id": r.grievance_id,
                "actor_user_id": r.actor_user_id,
                "actor_role": r.actor_role,
                "blocked_action": r.blocked_action,
                "detection_categories": list(r.detection_categories or []),
                "severity": r.severity,
                "outcome": r.outcome,
                "reason": r.reason,
                "created_at": format_iso(r.created_at),
            }
            for r in rows
        ],
    }


@app.post("/api/admin/security-events/demo", tags=["Security & Audit"])
def run_security_demo_check(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Run the isolated Extension 02 Phase D DEMO CHECK (zero production DB modification)."""
    eff = _effective_role(user.role)
    if eff not in ("POLICY_ADMIN", "SENIOR_OFFICER"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin or Senior Officer access required.")
    return run_ext02_demo_check(db=db)


# --- Standalone Batch Translation Endpoint (Citizen Language Selector Only) ---
# Does not alter any existing route, schema, table, or grievance logic.

_TRANSLATION_CACHE: Dict[tuple[str, str], str] = {}
_TRANSLATION_LANG_NAMES = {"hi": "Hindi (Devanagari script)", "mr": "Marathi (Devanagari script)"}


def _google_translate_single(text: str, target_lang: str) -> Optional[str]:
    try:
        with httpx.Client(timeout=8.0) as client:
            r = client.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "auto", "tl": target_lang, "dt": "t", "q": text},
            )
            if r.status_code != 200:
                return None
            data = r.json()
            if isinstance(data, list) and data and isinstance(data[0], list):
                out = "".join(part[0] for part in data[0] if isinstance(part, list) and part and part[0]).strip()
                return out or None
    except Exception:
        return None
    return None


def _gemini_translate_batch(texts: List[str], target_lang: str) -> Optional[List[str]]:
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return None
    lang_label = _TRANSLATION_LANG_NAMES.get(target_lang, target_lang)
    try:
        import json as _json
        import re as _re
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        env_model = (os.getenv("GEMINI_MODEL") or "").strip()
        candidates = []
        for m in (
            env_model,
            "gemini-3.5-flash-lite",
            "gemini-3.5-flash",
            "gemini-3.1-flash-lite",
            "gemini-2.5-flash",
        ):
            if m and m not in candidates:
                candidates.append(m)
        prompt = (
            f"Translate every string in the JSON array below into natural {lang_label}. "
            "Preserve all IDs (like GRV-2026-0026, INV-..., TASK-...), numbers, URLs, emails, and punctuation. "
            "Return ONLY a valid JSON array of strings with the exact same length and order as the input array.\n\n"
            + _json.dumps(texts, ensure_ascii=False)
        )
        for model_name in candidates:
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(temperature=0.1),
                )
                raw = (resp.text or "").strip()
                raw = _re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=_re.IGNORECASE).strip()
                parsed = _json.loads(raw)
                if isinstance(parsed, list) and len(parsed) == len(texts):
                    return [str(x).strip() if x is not None else texts[i] for i, x in enumerate(parsed)]
            except Exception as inner_exc:
                logger.warning("Gemini translate model %s failed: %s", model_name, type(inner_exc).__name__)
    except Exception as exc:
        logger.warning("Gemini batch translation fallback triggered: %s", type(exc).__name__)
    return None


@app.post("/api/translate", tags=["Localization"])
async def translate_texts(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Batch-translate citizen UI strings and complaint summaries into Hindi or Marathi (authenticated + rate-limited)."""
    _check_rate_limit(db, f"translate:user:{user.id}", 30)
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body.")
    target = str(body.get("target_lang") or "en").strip().lower()
    raw_texts = body.get("texts")
    if target not in ("en", "hi", "mr"):
        raise HTTPException(status_code=422, detail="target_lang must be 'en', 'hi', or 'mr'.")
    if not isinstance(raw_texts, list) or not raw_texts or len(raw_texts) > 60:
        raise HTTPException(status_code=422, detail="texts must be a non-empty list (max 60 items).")

    cleaned = [str(t or "")[:500] for t in raw_texts]
    if target == "en":
        return {"target_lang": "en", "translations": cleaned}

    results: List[Optional[str]] = [None] * len(cleaned)
    missing_idx: List[int] = []
    missing_texts: List[str] = []

    for i, txt in enumerate(cleaned):
        key_txt = txt.strip()
        if not key_txt:
            results[i] = txt
            continue
        ck = (target, key_txt)
        if ck in _TRANSLATION_CACHE:
            results[i] = _TRANSLATION_CACHE[ck]
        else:
            missing_idx.append(i)
            missing_texts.append(key_txt)

    if missing_texts:
        from starlette.concurrency import run_in_threadpool

        # Run blocking Gemini/HTTP translation off the event loop with bounded concurrency
        acquired = _TRANSLATE_SEMAPHORE.acquire(blocking=False)
        if not acquired:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Translation service is temporarily busy. Please retry shortly.",
                headers={"Retry-After": "2"},
            )
        try:
            def _do_translate():
                batch = _gemini_translate_batch(missing_texts, target)
                if batch is None:
                    batch = [_google_translate_single(t, target) or t for t in missing_texts]
                return batch

            translated_batch = await run_in_threadpool(_do_translate)
        finally:
            _TRANSLATE_SEMAPHORE.release()
        if len(_TRANSLATION_CACHE) > 2000:
            _TRANSLATION_CACHE.clear()
        for idx, orig_txt, tr_txt in zip(missing_idx, missing_texts, translated_batch):
            final_txt = tr_txt or orig_txt
            _TRANSLATION_CACHE[(target, orig_txt)] = final_txt
            results[idx] = final_txt

    return {
        "target_lang": target,
        "translations": [results[i] if results[i] is not None else cleaned[i] for i in range(len(cleaned))],
    }
