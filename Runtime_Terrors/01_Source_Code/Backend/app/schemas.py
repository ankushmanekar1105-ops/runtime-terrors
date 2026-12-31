"""
Pydantic v2 contract schemas for Runtime Terrors (HackFusion 4.0).

Aligned with docs/api.contract.md and the FastAPI route blueprint.
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


# --- Auth (4 Core Operations for 5 Roles) ---

class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # Rejects role, admin, manager, scope fields!
    name: str = Field(..., min_length=1, max_length=255)
    mobile_number: str = Field(..., min_length=10, max_length=15)
    taluka: str = Field(default="Nanded", min_length=1, max_length=100)
    secret: str = Field(..., min_length=4, max_length=64)


class SignupAcceptedResponse(BaseModel):
    status: str = "verification_pending"
    message: str


class CitizenVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(..., min_length=16, max_length=256)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identifier: str = Field(..., min_length=1, max_length=255)
    role: Optional[
        Literal["CITIZEN", "DUTY_OFFICER", "SUPERVISOR", "SENIOR_OFFICER", "POLICY_ADMIN"]
    ] = None
    secret: str = Field(..., min_length=1, max_length=128)
    totp_code: Optional[str] = Field(default=None, min_length=6, max_length=6)


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    identifier: str
    name: str
    taluka: str
    district: str = "Nanded"
    department_id: Optional[str] = None


class StaffInvitationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contact: str = Field(..., min_length=3, max_length=255)
    district: Optional[str] = Field(default=None, max_length=100)
    department_id: Optional[str] = Field(default=None, max_length=32)
    taluka: Optional[str] = Field(default=None, max_length=100)
    frontend_origin: Optional[str] = Field(default=None, max_length=255)


class StaffInvitationResponse(BaseModel):
    invitation_id: str
    target_role: str
    district: str
    department_id: Optional[str] = None
    taluka: Optional[str] = None
    status: str
    expires_at: str
    activation_url: Optional[str] = None
    whatsapp_url: Optional[str] = None
    mailto_url: Optional[str] = None
    message_text: Optional[str] = None
    email_sent: bool = False
    email_note: str = ""


class AcceptInvitationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(..., min_length=16, max_length=256)
    name: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=10, max_length=128)
    mfa_secret: Optional[str] = Field(default=None, min_length=16, max_length=64)
    totp_code: Optional[str] = Field(default=None, min_length=6, max_length=6)


class StaffDisableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(..., min_length=3, max_length=255)
    reassign_to_user_id: Optional[int] = None


class InvitationRevokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(default="Revoked by manager", min_length=3, max_length=255)


class SeniorOfficerInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=255)
    email: str = Field(..., min_length=5, max_length=255)
    whatsapp_number: Optional[str] = Field(default=None, max_length=20)
    district: Optional[str] = Field(default=None, max_length=100)
    frontend_origin: Optional[str] = Field(default=None, max_length=255)


class SeniorOfficerInviteResponse(BaseModel):
    invitation_id: str
    name: str
    email: str
    district: str
    target_role: str = "SENIOR_OFFICER"
    status: str = "PENDING"
    expires_at: str
    activation_url: str
    whatsapp_url: Optional[str] = None
    mailto_url: str
    message_text: str
    email_sent: bool = False
    email_note: str = ""


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_secret: str = Field(..., min_length=1, max_length=128)
    new_secret: str = Field(..., min_length=4, max_length=128)


class ForgotPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identifier: str = Field(..., min_length=3, max_length=255)
    frontend_origin: Optional[str] = Field(default=None, max_length=255)


class ForgotPasswordResponse(BaseModel):
    status: str = "ok"
    message: str
    account_type: Optional[str] = None
    mfa_required: bool = False
    expires_at: Optional[str] = None
    reset_token: Optional[str] = None
    reset_url: Optional[str] = None
    email_sent: bool = False
    email_note: str = ""


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(..., min_length=16, max_length=256)
    new_secret: str = Field(..., min_length=4, max_length=128)
    totp_code: Optional[str] = Field(default=None, min_length=6, max_length=6)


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
    policy_version: str = "V1"
    is_multi_department: bool = False
    planned_tasks: List[Dict[str, Any]] = Field(default_factory=list)
    original_complaint_text: Optional[str] = None
    original_language: str = "English"
    translated_complaint_text: Optional[str] = None
    translation_status: str = "NOT_NEEDED"
    translation_provider: str = "none"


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
    idempotency_key: Optional[str] = Field(default=None, max_length=128)
    draft_id: Optional[str] = Field(default=None, max_length=64)
    answers: Dict[str, Any] = Field(default_factory=dict)
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    draft_source: Optional[str] = Field(default=None, max_length=64)
    secondary_category_id: Optional[str] = Field(default=None, max_length=64)
    ai_suggested_department_id: Optional[str] = Field(default=None, max_length=32)
    ai_suggested_department: Optional[str] = Field(default=None, max_length=255)
    ai_error: Optional[bool] = False
    ai_planned_tasks: Optional[List[Dict[str, Any]]] = None
    original_complaint_text: Optional[str] = None
    original_language: Optional[str] = None
    translated_complaint_text: Optional[str] = None
    translation_status: Optional[str] = None
    translation_provider: Optional[str] = None


class CitizenAnswersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: Dict[str, Any] = Field(..., min_length=1)


class GrievanceSubmitResponse(BaseModel):
    grievance_id: str
    status: str
    priority: str
    department: str
    taluka: str
    sla_deadline: Optional[str] = None
    created_at: str
    message: str
    idempotency_key: Optional[str] = None
    duplicate_prevented: bool = False
    last_synced_at: Optional[str] = None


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
    last_synced_at: Optional[str] = None
    awaiting_citizen_reply: bool = False
    reminder_count: int = 0
    needs_human_attention: bool = False
    escalation_reason: Optional[str] = None
    citizen_display_status: str = "Submitted successfully"
    policy_version: str = "V1"
    missing_fields: List[str] = Field(default_factory=list)
    escalation_level: int = 0
    escalation_owner_role: str = "DUTY_OFFICER"
    prior_sla_deadline: Optional[str] = None
    original_complaint_text: Optional[str] = None
    original_language: Optional[str] = None
    translated_complaint_text: Optional[str] = None
    translation_status: str = "NOT_NEEDED"
    translation_provider: str = "none"
    is_multi_department: bool = False
    total_mandatory_tasks: int = 0
    completed_mandatory_tasks: int = 0
    progress_percent: int = 0
    eligible_for_closure: bool = True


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
    department_id: str = ""
    department: str
    assigned_to_user_id: Optional[int] = None
    assigned_officer: Optional[str] = None
    assigned_role: Optional[str] = None
    assigned_at: Optional[str] = None
    has_conflict: bool = False
    conflict_reason: Optional[str] = None
    ai_suggested_department: Optional[str] = None
    ai_suggested_department_id: Optional[str] = None
    ai_confidence: Optional[float] = None
    supervisor_queue_category: Optional[str] = None
    routing_source: Optional[str] = None
    pending_assignment: bool = False
    remaining_hours: Optional[float] = None
    evidence_count: int = 0
    evidence_attempt_count: int = 0
    max_evidence_attempts: int = 5
    evidence_locked_for_user_id: Optional[int] = None
    blocked_duty_officer_ids: List[int] = Field(default_factory=list)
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
    awaiting_citizen_reply: bool = False
    citizen_reply_requested_at: Optional[str] = None
    last_citizen_response_at: Optional[str] = None
    last_reminder_at: Optional[str] = None
    reminder_count: int = 0
    needs_human_attention: bool = False
    escalation_reason: Optional[str] = None
    last_synced_at: Optional[str] = None
    policy_version: str = "V1"
    missing_fields: List[str] = Field(default_factory=list)
    escalation_level: int = 0
    escalation_owner_role: str = "DUTY_OFFICER"
    prior_sla_deadline: Optional[str] = None
    original_complaint_text: Optional[str] = None
    original_language: Optional[str] = None
    translated_complaint_text: Optional[str] = None
    translation_status: str = "NOT_NEEDED"
    translation_provider: str = "none"
    is_multi_department: bool = False
    total_mandatory_tasks: int = 0
    completed_mandatory_tasks: int = 0
    progress_percent: int = 0
    eligible_for_closure: bool = True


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


class SupervisorDutyOfficerItem(BaseModel):
    user_id: int
    name: str
    email: Optional[str] = None
    department_id: str
    department_name: str = ""
    taluka: Optional[str] = None
    district: str = "Nanded"
    active_ticket_count: int = 0
    is_available: bool = True
    disabled_for_ticket: bool = False


class SupervisorDutyOfficerListResponse(BaseModel):
    department_id: Optional[str] = None
    total: int
    duty_officers: List[SupervisorDutyOfficerItem]


class SupervisorAssignRequest(BaseModel):
    duty_officer_user_id: int
    department_id: Optional[str] = Field(default=None, max_length=32)
    note: str = Field(default="", max_length=500)
    expected_rev: Optional[int] = Field(default=None, ge=1)


class SupervisorAssignResponse(BaseModel):
    grievance_id: str
    department_id: str
    department: str = ""
    assigned_to_user_id: int
    assigned_officer: str
    assigned_role: str
    assigned_at: str
    has_conflict: bool
    conflict_reason: Optional[str] = None
    pending_assignment: bool = False
    routing_source: str = "MANUAL_SUPERVISOR"
    rev: int = 1


class IncorrectAssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(..., min_length=5, max_length=1000)


class AdminCreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["SUPERVISOR", "DUTY_OFFICER", "SENIOR_OFFICER", "POLICY_ADMIN"]
    name: str = Field(..., min_length=1, max_length=255)
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=10, max_length=128)
    department_id: Optional[str] = Field(default=None, max_length=32)
    taluka: Optional[str] = Field(default="Nanded", max_length=100)
    district: Optional[str] = Field(default="Nanded", max_length=100)
    mfa_secret: Optional[str] = Field(default=None, min_length=16, max_length=64)


class GlobalSupervisorReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=255)
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=10, max_length=128)
    reason: str = Field(..., min_length=3, max_length=500)
    district: Optional[str] = Field(default="Nanded", max_length=100)
    mfa_secret: Optional[str] = Field(default=None, min_length=16, max_length=64)


class GlobalSupervisorMigrateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keep_user_id: int
    reason: str = Field(default="Consolidated into single Global Supervisor", min_length=3, max_length=500)


class DepartmentStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: bool
    reason: str = Field(default="Admin status update", max_length=300)


class AssignmentHistoryItem(BaseModel):
    id: int
    grievance_id: str
    task_id: Optional[str] = None
    event_type: str
    from_department_id: Optional[str] = None
    to_department_id: Optional[str] = None
    from_user_id: Optional[int] = None
    to_user_id: Optional[int] = None
    from_label: Optional[str] = None
    to_label: Optional[str] = None
    actor_user_id: Optional[int] = None
    actor_role: Optional[str] = None
    actor_label: Optional[str] = None
    reason: Optional[str] = None
    ai_suggested_department_id: Optional[str] = None
    ai_confidence: Optional[float] = None
    created_at: str


# --- Aux ---

class DisputeRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)
    rev: Optional[int] = None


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


# --- Drafts, Private Attachments, Evidence & Manual Review (NO visual AI) ---

class DraftCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    raw_text: str = Field(default="", max_length=5000)
    category_id: Optional[str] = Field(default=None, max_length=32)
    taluka: str = Field(default="Nanded", max_length=100)
    locality: str = Field(default="Unspecified", max_length=120)
    answers_json: Dict[str, Any] = Field(default_factory=dict)


class DraftResponse(BaseModel):
    draft_id: str
    status: str
    taluka: str
    locality: str
    category_id: Optional[str] = None
    raw_text: str
    rev: int
    attachment_ids: List[str] = Field(default_factory=list)


class AttachmentAcceptedResponse(BaseModel):
    attachment_id: str
    purpose: str
    scan_status: str
    validated_mime: str
    byte_size: int


class AttachmentMetadataResponse(BaseModel):
    attachment_id: str
    purpose: str
    scan_status: str
    validated_mime: str
    width: int
    height: int
    byte_size: int
    repair_cycle: int
    location_reference: Optional[str] = None
    landmark_confirmed: bool = False
    preview_available: bool = False
    uploaded_at: str
    # NOTE: restricted_lat, restricted_lon, restricted_accuracy_m & raw EXIF are NEVER exposed!


class EvidenceLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rev: int = Field(..., ge=1)
    baseline_attachment_id: Optional[str] = Field(default=None, max_length=64)
    after_attachment_id: Optional[str] = Field(default=None, max_length=64)
    task_id: Optional[str] = Field(default=None, max_length=64)
    work_note: str = Field(default="", max_length=2000)
    landmark_confirmed: bool = False


class EvidenceResponse(BaseModel):
    evidence_id: str
    grievance_id: str
    task_id: Optional[str] = None
    repair_cycle: int
    evidence_mode: str
    baseline_attachment_id: Optional[str] = None
    after_attachment_id: Optional[str] = None
    work_note: str
    landmark_confirmed: bool
    uncertainty_flags: List[str] = Field(default_factory=list)
    review_decision: str
    reviewer_user_id: Optional[int] = None
    review_reason: Optional[str] = None
    reviewed_at: Optional[str] = None
    ai_assessment_status: str = "NOT_RUN"
    ai_evidence_ids: List[str] = Field(default_factory=list)
    ai_uncertainty: Optional[str] = None
    ai_model_version: Optional[str] = None
    ai_findings: List[Dict[str, Any]] = Field(default_factory=list)
    verdict: Optional[str] = None
    difference_score: Optional[float] = None
    attempt_count: int = 0
    max_attempts: int = 5
    remaining_attempts: int = 5
    locked_for_user_id: Optional[int] = None
    escalated_to_supervisor: bool = False
    created_at: str


class EvidenceReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["APPROVED", "REJECTED", "NEEDS_MORE_EVIDENCE"]
    reason: str = Field(..., min_length=3, max_length=1000)


# --- Policy Admin Dashboard (Single Schema V1-V4) ---

class PolicyDemoResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal["RESET_DEMO_POLICY"]


class LivePolicyFieldDef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field_id: str = Field(..., pattern="^[a-z][a-z0-9_]{0,47}$")
    prompt: str = Field(..., min_length=2, max_length=240)
    kind: Literal["text", "integer", "boolean", "enum"]
    rule: str = Field(default="", max_length=240)


class LivePolicyPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grievance_id: Optional[str] = Field(default=None, min_length=3, max_length=64)
    category_id: Optional[str] = Field(default=None, pattern="^C[0-9]{3}$")
    taluka: Optional[str] = Field(default=None, min_length=2, max_length=64)
    department_id: Optional[str] = Field(default=None, pattern="^D[0-9]{3}$")
    sla_days: Optional[int] = Field(default=None, ge=1, le=3650)
    new_deadline: Optional[str] = Field(default=None, max_length=64)
    require_review: Optional[bool] = None
    add_required_fields: List[LivePolicyFieldDef] = Field(default_factory=list)
    reason: str = Field(..., min_length=3, max_length=400)
    expected_rev: Optional[int] = Field(default=None, ge=1)
    idempotency_key: Optional[str] = Field(default=None, max_length=128)


# --- AI Chatbot ---

class ChatHistoryItem(BaseModel):
    role: Literal["user", "assistant", "model"]
    content: str = Field(..., min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    history: List[ChatHistoryItem] = Field(default_factory=list, max_length=30)


class ChatResponse(BaseModel):
    reply: str


# --- Extension 05: Silent Citizens & Poor Connectivity ---

class DraftSaveRequest(BaseModel):
    draft_id: Optional[str] = Field(default=None, max_length=64)
    client_token: Optional[str] = Field(default=None, max_length=128)
    language: str = Field(default="en", max_length=32)
    taluka: str = Field(default="Nanded", max_length=100)
    category_id: str = Field(default="", max_length=64)
    custom_category: str = Field(default="", max_length=255)
    area_type: str = Field(default="", max_length=32)
    locality: str = Field(default="", max_length=255)
    raw_text: str = Field(default="", max_length=5000)
    answers_json: Dict[str, Any] = Field(default_factory=dict)
    attachment_meta: Dict[str, Any] = Field(default_factory=dict)


class DraftItemResponse(BaseModel):
    draft_id: str
    language: str
    taluka: str
    category_id: str
    custom_category: str
    area_type: str
    locality: str
    raw_text: str
    attachment_meta: Dict[str, Any] = Field(default_factory=dict)
    status: str
    rev: int = 1
    attachment_ids: List[str] = Field(default_factory=list)
    last_saved_at: str
    created_at: str


class FollowUpRequest(BaseModel):
    message_type: Literal["INFO_REQUEST", "RESOLUTION_UPDATE"] = "INFO_REQUEST"
    message_text: str = Field(..., min_length=3, max_length=2000)
    requires_response: bool = True


class CitizenReplyRequest(BaseModel):
    message_text: str = Field(..., min_length=1, max_length=2000)


class RemindRequest(BaseModel):
    message: Optional[str] = Field(default=None, max_length=1000)


class EscalateRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)
    reason_code: str = Field(default="MANUAL", max_length=48)


class SweepRequest(BaseModel):
    simulate_hours_forward: int = Field(default=0, ge=0, le=720)
    reminder_interval_hours: Optional[int] = Field(default=None, ge=1, le=720)


# --- Extension 06: Recurring Hotspots & Possible Root Causes ---

HotspotInspectionStatus = Literal[
    "PENDING_REVIEW", "APPROVED", "REJECTED", "MODIFIED", "ASSIGNED", "COMPLETED"
]


class HotspotAnalyzeRequest(BaseModel):
    use_ai: bool = True


class HotspotDemoRequest(BaseModel):
    scope: Literal["DEMO_A", "DEMO_B", "BOTH"] = "BOTH"
    use_ai: bool = True


class HotspotReviewRequest(BaseModel):
    inspection_status: HotspotInspectionStatus
    assigned_inspector: Optional[str] = Field(default=None, max_length=255)
    recommendation_text: Optional[str] = Field(default=None, max_length=2000)
    inspection_findings: Optional[str] = Field(default=None, max_length=4000)
    officer_notes: Optional[str] = Field(default=None, max_length=2000)


# --- Extension 03: Department Dependencies & Hand-off Loops ---

TaskStatusValue = Literal[
    "PENDING", "READY", "IN_PROGRESS", "BLOCKED", "ON_HOLD", "PENDING_VERIFICATION", "COMPLETED", "REJECTED", "ESCALATED"
]


class TaskCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: Optional[str] = Field(default=None, max_length=64)
    title: str = Field(..., min_length=2, max_length=255)
    description: str = Field(default="", max_length=2000)
    department_id: str = Field(..., min_length=1, max_length=64)
    assigned_officer_id: Optional[int] = None
    assigned_officer_name: Optional[str] = Field(default=None, max_length=255)
    priority: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"] = "MEDIUM"
    is_mandatory: bool = True
    deadline_hours: int = Field(default=48, ge=1, le=2400)
    relative_deadline_hours: Optional[int] = Field(default=None, ge=1, le=2400)
    depends_on_task_ids: List[str] = Field(default_factory=list)
    readiness_condition: Optional[str] = Field(default=None, max_length=500)


class TaskVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verified: bool = True
    verification_notes: str = Field(default="", max_length=2000)


class TaskReadinessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notes: str = Field(default="", max_length=1000)


class TaskReopenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(..., min_length=3, max_length=1000)


class TaskCompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grievance_id: Optional[str] = Field(default=None, max_length=64)
    completion_remarks: str = Field(default="", max_length=2000)
    progress_notes: Optional[str] = Field(default=None, max_length=2000)


class TaskUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Optional[TaskStatusValue] = None
    completion_remarks: Optional[str] = Field(default=None, max_length=2000)
    progress_notes: Optional[str] = Field(default=None, max_length=2000)
    meaningful_progress: Optional[bool] = None
    reason: Optional[str] = Field(default=None, max_length=1000)


class TaskAssignRequest(BaseModel):
    department_id: Optional[str] = Field(default=None, max_length=64)
    assigned_officer_id: Optional[int] = None
    assigned_officer_name: str = Field(..., min_length=1, max_length=255)
    reason: str = Field(default="Ownership assignment", max_length=1000)


class TaskTransferRequest(BaseModel):
    to_department_id: str = Field(..., min_length=1, max_length=64)
    to_officer_id: Optional[int] = None
    to_officer_name: Optional[str] = Field(default=None, max_length=255)
    reason: str = Field(..., min_length=2, max_length=1000)
    progress_notes: str = Field(default="", max_length=2000)
    meaningful_progress: bool = False


class TaskDependencyRequest(BaseModel):
    depends_on_task_id: str = Field(..., min_length=1, max_length=64)


class ResolveLoopRequest(BaseModel):
    assigned_department_id: str = Field(..., min_length=1, max_length=64)
    assigned_officer_id: Optional[int] = None
    assigned_officer_name: str = Field(..., min_length=1, max_length=255)
    decision: str = Field(..., min_length=3, max_length=2000)
    override_reason: str = Field(..., min_length=3, max_length=1000)
    resume_status: Optional[Literal["READY", "IN_PROGRESS", "BLOCKED", "ON_HOLD"]] = None


class TaskDemoRequest(BaseModel):
    scope: Literal["DEMO_A", "DEMO_B", "BOTH", "GRV_2026_0006"] = "BOTH"
