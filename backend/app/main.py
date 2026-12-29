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
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.agents import (
    find_duplicate_cluster,
    log_ai_action,
    mask_pii,
    run_action_dispatcher,
    run_intake_agent,
    run_policy_and_predictive_gate,
    run_rag_agent,
)
from app.database import (
    AuditLog,
    CategoryMaster,
    DepartmentDirectory,
    GrievanceTicket,
    RagCase,
    SessionLocal,
    User,
    WebhookLog,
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
from app.rag_store import index_historical_grievances, persist_and_index_rag_case
from app.schemas import (
    AudioDraftResponse,
    AuthResponse,
    CategoryItem,
    ChatRequest,
    ChatResponse,
    CitizenTicketItem,
    CitizenTicketListResponse,
    DisputeRequest,
    GrievanceDraftRequest,
    GrievanceDraftResponse,
    GrievanceSubmitRequest,
    GrievanceSubmitResponse,
    HealthResponse,
    LoginRequest,
    OfficerTicketItem,
    OfficerTicketListResponse,
    OfficerTicketUpdateRequest,
    OfficerTicketUpdateResponse,
    SignupRequest,
    SimilarCaseSchema,
    WebhookLogItem,
)
from app.security import (
    create_access_token,
    decode_access_token,
    generate_salt,
    hash_secret,
    verify_secret,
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


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("Starting Runtime Terrors Grievance Redressal API...")
    init_db_and_load_csvs()
    index_historical_grievances()
    _init_langfuse()
    yield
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

# CORS middleware
_raw_origins = os.getenv("CORS_ORIGINS", "*").strip()
_cors_origins = ["*"] if _raw_origins == "*" else [o.strip() for o in _raw_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=(_cors_origins != ["*"]),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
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
    return await call_next(request)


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

    user = db.query(User).filter(User.id == user_id, User.is_active == True).first()  # noqa: E712
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account not found or inactive.")
    return user


def require_citizen(user: User = Depends(get_current_user)) -> User:
    if user.role != "CITIZEN":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Citizen access required.")
    return user


def require_officer(user: User = Depends(get_current_user)) -> User:
    if user.role != "OFFICER":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Officer access required.")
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


def _to_citizen_item(t: GrievanceTicket) -> CitizenTicketItem:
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
    )


def _to_officer_item(t: GrievanceTicket) -> OfficerTicketItem:
    return OfficerTicketItem(
        grievance_id=t.grievance_id,
        citizen_name="Protected Citizen" if str(t.citizen_contact or "").startswith("HIDDEN:") else (t.citizen_name or "Anonymous Citizen"),
        citizen_mobile=_redact_contact_for_response(t.citizen_contact),
        summary=t.ai_summary or "",
        masked_text=t.masked_text or "",
        category_id=t.category_id or "",
        department=t.department or "",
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


@app.get("/api/stats", tags=["Health"])
def public_stats(db: Session = Depends(get_db)):
    """Public aggregate counts compatible with frontend/js/app.js."""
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
    return {
        "solved": solved,
        "in_progress": in_progress,
        "waiting": waiting,
        "citizens": citizens,
        "urban": None,
        "rural": None,
        "unknown": solved + in_progress + waiting,
        "sample": sample,
    }


# --- Auth ---

@app.post("/api/auth/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED, tags=["Auth"])
def signup(req: SignupRequest, db: Session = Depends(get_db)):
    mobile = re.sub(r"\D", "", req.mobile_number)
    if len(mobile) != 10:
        raise HTTPException(status_code=400, detail="Mobile number must be exactly 10 digits.")
    if not re.fullmatch(r"\d{4}", req.secret.strip()):
        raise HTTPException(status_code=400, detail="PIN must be exactly 4 digits.")
    if db.query(User).filter(User.mobile_number == mobile).first():
        raise HTTPException(status_code=400, detail="Mobile number is already registered.")

    salt = generate_salt()
    user = User(
        role="CITIZEN",
        mobile_number=mobile,
        email=None,
        name=req.name.strip(),
        taluka=(req.taluka or "Nanded").strip(),
        salt=salt,
        password_hash=hash_secret(req.secret.strip(), salt),
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(
        user_id=user.id,
        role=user.role,
        identifier=mobile,
        name=user.name,
        taluka=user.taluka,
    )
    return AuthResponse(
        access_token=token,
        token_type="bearer",
        role=user.role,
        identifier=mobile,
        name=user.name,
        taluka=user.taluka,
    )


@app.post("/api/auth/login", response_model=AuthResponse, tags=["Auth"])
def login(req: LoginRequest, db: Session = Depends(get_db)):
    ident = req.identifier.strip()
    if req.role == "CITIZEN":
        mobile = re.sub(r"\D", "", ident)
        user = db.query(User).filter(User.role == "CITIZEN", User.mobile_number == mobile).first()
        if not user:
            raise HTTPException(status_code=404, detail="Mobile number not registered.")
        identifier_out = user.mobile_number or mobile
    else:
        email = ident.lower()
        user = db.query(User).filter(User.role == "OFFICER", func.lower(User.email) == email).first()
        if not user:
            raise HTTPException(status_code=401, detail="Invalid officer credentials.")
        identifier_out = user.email or email

    if not user.is_active or not verify_secret(req.secret.strip(), user.salt, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid PIN/password.")

    token = create_access_token(
        user_id=user.id,
        role=user.role,
        identifier=identifier_out,
        name=user.name,
        taluka=user.taluka,
    )
    return AuthResponse(
        access_token=token,
        token_type="bearer",
        role=user.role,
        identifier=identifier_out,
        name=user.name,
        taluka=user.taluka,
    )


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
    rag_query = f"{intake['masked_text']} {intake.get('english_summary', '')}".strip()
    rag_out = run_rag_agent(rag_query)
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
    return GrievanceDraftResponse(
        masked_text=intake["masked_text"],
        category_id=category.category_id,
        department=category.department_name or "District Grievance Coordination Cell",
        taluka=intake["taluka"],
        summary=intake["ai_summary"],
        priority=gate["priority"],
        estimated_sla_hours=gate["estimated_sla_hours"],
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
            detail="Audio transcription is temporarily unavailable because Gemini API is offline.",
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
    background_tasks: BackgroundTasks,
    user: User = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    category = db.query(CategoryMaster).filter(CategoryMaster.category_id == req.category_id).first()
    if not category:
        raise HTTPException(status_code=400, detail=f"Unknown category_id: {req.category_id}")

    masked = req.masked_text or mask_pii(req.raw_text)
    is_protected = bool(category.sensitive or category.identity_hiding)
    raw_stored = masked if is_protected else req.raw_text
    contact_stored = f"HIDDEN:{user.mobile_number or user.email or user.id}" if is_protected else (user.mobile_number or user.email)

    cluster_id, dup_count = find_duplicate_cluster(db, category.category_id, req.taluka, masked)
    final_cluster_id = req.duplicate_cluster_id or cluster_id

    initial_status = "HUMAN_REVIEW" if (is_protected or not category.auto_resolve_eligible) else "OPEN"
    now = utcnow()
    sla_deadline = now + timedelta(hours=int(req.estimated_sla_hours or (category.sla_days * 24)))
    gid = _generate_grievance_id(db)

    ticket = GrievanceTicket(
        grievance_id=gid,
        citizen_user_id=user.id,
        citizen_name=user.name,
        citizen_contact=contact_stored,
        language=req.language or "English",
        raw_text=raw_stored,
        masked_text=masked,
        ai_summary=mask_pii(req.summary),
        category_id=category.category_id,
        department_id=category.department_id,
        department=category.department_name or req.department,
        assigned_officer=category.default_assignee,
        taluka=req.taluka.strip(),
        locality=(req.locality or "Unspecified").strip() or "Unspecified",
        priority=(req.priority or category.default_priority or "MEDIUM").upper(),
        status=initial_status,
        policy_gate_reason="Mandatory human review (sensitive/protected category)" if is_protected else "Routed via AI draft confirmation",
        suggested_sop=req.suggested_sop or "",
        incident_cluster_id=final_cluster_id,
        duplicate_count=dup_count,
        estimated_sla_hours=req.estimated_sla_hours,
        sla_deadline=sla_deadline,
        resolution_notes="",
        rag_indexed=False,
        created_at=now,
        updated_at=now,
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)

    log_ai_action(
        db=db,
        grievance_id=gid,
        action_type="TICKET_SUBMITTED",
        confidence=1.0,
        reasoning=f"Submitted to {ticket.department} with status={initial_status}, cluster={final_cluster_id}.",
        actor="CITIZEN_PORTAL",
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
        message="Grievance submitted and routed successfully.",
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
        tickets=[_to_citizen_item(t) for t in tickets],
    )


@app.get("/api/grievances/{grievance_id}", tags=["Grievances"])
def get_grievance_detail(
    grievance_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    if user.role != "OFFICER" and ticket.citizen_user_id != user.id:
        raise HTTPException(status_code=403, detail="You do not have access to this grievance.")

    logs = (
        db.query(AuditLog)
        .filter(AuditLog.grievance_id == grievance_id)
        .order_by(AuditLog.id.asc())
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
    return {
        "grievance_id": ticket.grievance_id,
        "citizen_name": "Protected Citizen" if str(ticket.citizen_contact or "").startswith("HIDDEN:") else ticket.citizen_name,
        "citizen_contact": _redact_contact_for_response(ticket.citizen_contact),
        "summary": ticket.ai_summary or "",
        "masked_text": ticket.masked_text or "",
        "category_id": ticket.category_id,
        "department": ticket.department,
        "taluka": ticket.taluka,
        "locality": ticket.locality or "Unspecified",
        "priority": ticket.priority,
        "status": ticket.status,
        "suggested_sop": ticket.suggested_sop or "",
        "policy_gate_reason": ticket.policy_gate_reason,
        "duplicate_cluster_id": ticket.incident_cluster_id,
        "cluster_size": cluster_size,
        "sla_deadline": format_iso(ticket.sla_deadline),
        "sla_breach_risk": bool(ticket.sla_breach_risk),
        "resolution_notes": ticket.resolution_notes or "",
        "rag_indexed": bool(ticket.rag_indexed),
        "created_at": format_iso(ticket.created_at),
        "updated_at": format_iso(ticket.updated_at),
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
    if user.role != "OFFICER" and ticket.citizen_user_id != user.id:
        raise HTTPException(status_code=403, detail="You do not have access to dispute this grievance.")

    ticket.status = "HUMAN_REVIEW"
    ticket.policy_gate_reason = f"Disputed: {mask_pii(req.reason)}"
    ticket.updated_at = utcnow()
    db.commit()
    db.refresh(ticket)

    log_ai_action(
        db=db,
        grievance_id=grievance_id,
        action_type="TICKET_DISPUTED",
        confidence=1.0,
        reasoning=f"Ticket reopened to HUMAN_REVIEW. Reason: {mask_pii(req.reason)}",
        actor="HUMAN_OFFICER" if user.role == "OFFICER" else "CITIZEN_PORTAL",
    )
    background_tasks.add_task(_bg_dispatch_webhook, grievance_id, ticket.department_id or "", "TICKET_DISPUTED")

    return {
        "grievance_id": grievance_id,
        "status": ticket.status,
        "message": "Dispute recorded and ticket reopened for human review.",
    }


# --- Officer Flow ---

@app.get("/api/officer/tickets", response_model=OfficerTicketListResponse, tags=["Officer"])
def list_officer_tickets(
    ticket_status: Optional[str] = Query(default=None, alias="status"),
    taluka: Optional[str] = Query(default=None),
    priority: Optional[str] = Query(default=None),
    department: Optional[str] = Query(default=None),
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
    tickets = query.order_by(GrievanceTicket.created_at.desc()).all()
    return OfficerTicketListResponse(
        total=len(tickets),
        tickets=[_to_officer_item(t) for t in tickets],
    )


@app.patch("/api/officer/tickets/{grievance_id}", response_model=OfficerTicketUpdateResponse, tags=["Officer"])
def update_officer_ticket(
    grievance_id: str,
    req: OfficerTicketUpdateRequest,
    background_tasks: BackgroundTasks,
    user: User = Depends(require_officer),
    db: Session = Depends(get_db),
):
    ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == grievance_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Grievance not found.")

    ticket.status = req.status
    if req.resolution_notes is not None:
        ticket.resolution_notes = req.resolution_notes.strip()
    now = utcnow()
    ticket.updated_at = now
    db.commit()
    db.refresh(ticket)

    if req.status == "RESOLVED":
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
async def mock_webhook_receiver(request: Request):
    body = await request.json()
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
async def chat_with_gemini(request: Request):
    """Handle multi-turn AI assistant chat requests securely via Google Gemini."""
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
