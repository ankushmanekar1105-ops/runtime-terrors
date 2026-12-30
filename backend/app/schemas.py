"""
Pydantic v2 contract schemas for Runtime Terrors (HackFusion 4.0).

Aligned with docs/api.contract.md and the FastAPI route blueprint.
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


# --- Auth ---

class SignupRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    mobile_number: str = Field(..., min_length=10, max_length=15)
    taluka: str = Field(default="Nanded", min_length=1, max_length=100)
    secret: str = Field(..., min_length=4, max_length=64)


class LoginRequest(BaseModel):
    identifier: str = Field(..., min_length=1, max_length=255)
    role: Literal["CITIZEN", "OFFICER"]
    secret: str = Field(..., min_length=1, max_length=128)


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    identifier: str
    name: str
    taluka: str


# --- Citizen Draft & Submit ---

class SimilarCaseSchema(BaseModel):
    grievance_id: str
    similarity_score: float
    resolution_text: str
    resolution_days: float = 3.0


class GrievanceDraftRequest(BaseModel):
    raw_text: str = Field(..., min_length=3, max_length=5000)
    language: str = Field(default="en", max_length=32)
    taluka: str = Field(default="Nanded", max_length=100)


class GrievanceDraftResponse(BaseModel):
    masked_text: str
    category_id: str
    department: str
    taluka: str
    summary: str
    priority: str
    estimated_sla_hours: int
    duplicate_cluster_id: Optional[str] = None
    duplicate_count: int = 1
    suggested_sop: str = ""
    similar_cases: List[SimilarCaseSchema] = Field(default_factory=list)
    locality: str = "Unspecified"
    urgency: str = "Medium"
    confidence: float = 0.0
    detected_language: str = "English"
    missing_details: List[str] = Field(default_factory=list)
    requires_citizen_confirmation: bool = True
    ai_offline: bool = False
    draft_source: str = "gemini"
    ai_warning: Optional[str] = None
    secondary_category_id: Optional[str] = None


class AudioDraftResponse(GrievanceDraftResponse):
    transcript: str = ""
    transcription_source: str = "gemini"


class GrievanceSubmitRequest(BaseModel):
    raw_text: str = Field(..., min_length=3, max_length=5000)
    masked_text: Optional[str] = None
    category_id: str = Field(..., min_length=1, max_length=64)
    department: str = Field(..., min_length=1, max_length=255)
    taluka: str = Field(..., min_length=1, max_length=100)
    summary: str = Field(..., min_length=1, max_length=1000)
    priority: str = Field(default="MEDIUM", max_length=20)
    estimated_sla_hours: int = Field(default=72, ge=1, le=2400)
    duplicate_cluster_id: Optional[str] = None
    suggested_sop: Optional[str] = None
    language: Optional[str] = "English"
    locality: str = "Unspecified"


class GrievanceSubmitResponse(BaseModel):
    grievance_id: str
    status: str
    priority: str
    department: str
    taluka: str
    sla_deadline: Optional[str] = None
    created_at: str
    message: str


class CitizenTicketItem(BaseModel):
    grievance_id: str
    summary: str
    masked_text: str
    department: str
    taluka: str
    locality: str = "Unspecified"
    priority: str
    status: str
    sla_deadline: Optional[str] = None
    resolution_notes: str = ""
    created_at: str


class CitizenTicketListResponse(BaseModel):
    total: int
    tickets: List[CitizenTicketItem]


# --- Officer ---

class OfficerTicketItem(BaseModel):
    grievance_id: str
    citizen_name: str
    citizen_mobile: str
    summary: str
    masked_text: str
    category_id: str
    department: str
    taluka: str
    locality: str = "Unspecified"
    priority: str
    status: str
    duplicate_cluster_id: Optional[str] = None
    suggested_sop: str = ""
    sla_deadline: Optional[str] = None
    resolution_notes: str = ""
    created_at: str
    rag_indexed: bool = False
    sla_breach_risk: bool = False


class OfficerTicketListResponse(BaseModel):
    total: int
    tickets: List[OfficerTicketItem]


TicketUpdateStatus = Literal["OPEN", "IN_PROGRESS", "RESOLVED", "HUMAN_REVIEW", "CLOSED"]


class OfficerTicketUpdateRequest(BaseModel):
    status: TicketUpdateStatus
    resolution_notes: str = ""


class OfficerTicketUpdateResponse(BaseModel):
    grievance_id: str
    status: str
    resolution_notes: str
    updated_at: str
    rag_indexed: bool


# --- Aux ---

class DisputeRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)


class HealthResponse(BaseModel):
    status: str
    service: str
    docs: str


class CategoryItem(BaseModel):
    category_id: str
    category_name: str
    subcategory_name: Optional[str] = None
    department_id: str
    department_name: Optional[str] = None
    sla_days: int
    sensitive: bool
    identity_hiding: bool
    default_priority: str
    auto_resolve_eligible: bool
    policy_note: Optional[str] = None


class AuditLogItem(BaseModel):
    id: int
    grievance_id: str
    action_type: str
    actor: str
    model: str
    confidence: float
    timestamp: str
    reasoning: str


class WebhookLogItem(BaseModel):
    id: int
    grievance_id: str
    event_type: str
    target_url: str
    channel: str
    payload: Optional[Dict[str, Any]] = None
    status_code: int
    delivery_status: str
    response_body: Optional[str] = None
    attempt_count: int
    signature: Optional[str] = None
    timestamp: str


# --- AI Chatbot ---

class ChatHistoryItem(BaseModel):
    role: Literal["user", "assistant", "model"]
    content: str = Field(..., min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    history: List[ChatHistoryItem] = Field(default_factory=list, max_length=30)


class ChatResponse(BaseModel):
    reply: str


# --- Extension 04: Field Verification & Anti-Spoofing ---

EvidenceReviewDecision = Literal["APPROVED", "REJECTED", "REQUEST_MORE_EVIDENCE"]


class EvidenceFindingItem(BaseModel):
    code: str
    detail: str
    related_grievance_id: Optional[str] = None


class EvidencePhotoMeta(BaseModel):
    available: bool = False
    download_url: Optional[str] = None
    mime_type: Optional[str] = None
    sha256: Optional[str] = None
    phash: Optional[str] = None
    dhash: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    blur_score: Optional[float] = None
    exif: Dict[str, Any] = Field(default_factory=dict)
    note_text: str = ""
    submitted_by: Optional[int] = None
    uploaded_at: Optional[str] = None


class EvidenceSubmissionResponse(BaseModel):
    id: int
    grievance_id: str
    evidence_mode: str = "before_after"
    before_photo: EvidencePhotoMeta
    after_photo: EvidencePhotoMeta
    ai_verdict: str
    ai_source: str
    ai_explanation: str
    ai_disclaimer: str
    matched: List[EvidenceFindingItem] = Field(default_factory=list)
    suspicious: List[EvidenceFindingItem] = Field(default_factory=list)
    uncertain: List[EvidenceFindingItem] = Field(default_factory=list)
    needs_human_review: bool = True
    review_decision: str = "PENDING"
    human_reviewer_id: Optional[int] = None
    review_notes: str = ""
    reviewed_at: Optional[str] = None
    ticket_status: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class EvidenceListResponse(BaseModel):
    grievance_id: str
    total: int
    submissions: List[EvidenceSubmissionResponse]


class EvidenceReviewRequest(BaseModel):
    decision: EvidenceReviewDecision
    review_notes: str = Field(default="", max_length=2000)
