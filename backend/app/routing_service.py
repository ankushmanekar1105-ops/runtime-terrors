"""Department-scoped assignment and conflict-based routing service.

Rules:
- Clean (no-conflict) complaints auto-assign directly to the least-loaded active
  DUTY_OFFICER in the complaint's department (alias-aware for Policy V2-V4 IDs).
- Conflicted complaints route strictly to that same department's SUPERVISOR with
  a clear `conflict_reason` explaining why supervisor review is required.
- Legacy OFFICER accounts (no department_id) are preserved without disrupting
  existing single-role workflows.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Iterable, List, Optional, Set, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.agents import log_ai_action, mask_pii
from app.connectivity_service import create_notification
from app.database import GrievanceTicket, User, utcnow

logger = logging.getLogger(__name__)

# Policy V2-V4 cell IDs map cleanly back to their parent departments.
_DEPARTMENT_ALIAS_GROUPS: Tuple[Tuple[str, ...], ...] = (
    ("D001", "D021"),  # Public Works / Road Inspection Cell
    ("D002", "D022"),  # Water Supply / Water Operations Cell
    ("D003", "D023"),  # Sanitation / Drainage Operations Cell
    ("D004", "D026"),  # Health / Health Facility Inspection Cell
)

_ACTIVE_OPEN_STATUSES = ("OPEN", "IN_PROGRESS", "HUMAN_REVIEW")
_FALLBACK_DRAFT_SOURCES = {
    "offline_fallback",
    "fallback",
    "keyword_fallback",
    "heuristic_fallback",
    "deterministic_fallback",
}


def get_conflict_confidence_threshold() -> float:
    try:
        val = float(os.getenv("CONFLICT_CONFIDENCE_THRESHOLD", "0.60").strip())
        return max(0.0, min(1.0, val))
    except (TypeError, ValueError, AttributeError):
        return 0.60


def normalize_department_id(dept_id: Optional[str]) -> str:
    return (dept_id or "").strip().upper()


def equivalent_department_ids(dept_id: Optional[str]) -> Set[str]:
    norm = normalize_department_id(dept_id)
    if not norm:
        return set()
    for group in _DEPARTMENT_ALIAS_GROUPS:
        if norm in group:
            return set(group)
    return {norm}


def departments_match(dept_a: Optional[str], dept_b: Optional[str]) -> bool:
    a = normalize_department_id(dept_a)
    b = normalize_department_id(dept_b)
    if not a or not b:
        return False
    return b in equivalent_department_ids(a)


def _append_reason(existing: Optional[str], new_reason: str) -> str:
    clean = mask_pii((new_reason or "").strip())
    if not clean:
        return (existing or "").strip()
    parts = [p.strip() for p in (existing or "").split(";") if p.strip()]
    if clean.lower() not in {p.lower() for p in parts}:
        parts.append(clean)
    return "; ".join(parts)


def evaluate_conflict(
    *,
    status: str = "OPEN",
    department_id: Optional[str] = None,
    category_id: Optional[str] = None,
    is_protected: bool = False,
    confidence: Optional[float] = None,
    draft_source: Optional[str] = None,
    secondary_category_id: Optional[str] = None,
    linked_tasks: Optional[Iterable] = None,
    escalation_level: int = 0,
    needs_human_attention: bool = False,
    is_disputed: bool = False,
    has_handoff_loop: bool = False,
    evidence_verdict: Optional[str] = None,
    evidence_review_decision: Optional[str] = None,
    missing_owner: bool = False,
) -> Tuple[bool, Optional[str]]:
    """Evaluate all conflict triggers for a complaint and return (has_conflict, conflict_reason)."""
    reasons: List[str] = []

    norm_status = (status or "").strip().upper()
    norm_cat = (category_id or "").strip().upper()
    norm_dept = normalize_department_id(department_id)
    norm_src = (draft_source or "").strip().lower()
    norm_verdict = (evidence_verdict or "").strip().upper()
    norm_review = (evidence_review_decision or "").strip().upper()

    # 1. Sensitive / human-review category or missing owner
    if is_protected or norm_status == "HUMAN_REVIEW" or norm_cat == "C030":
        reasons.append(f"Human review required ({norm_cat or 'protected category'})")
    if missing_owner or not norm_dept:
        reasons.append("Missing department owner")

    # 2. Ambiguous / low-confidence classification or offline_fallback draft
    threshold = get_conflict_confidence_threshold()
    if norm_src in _FALLBACK_DRAFT_SOURCES:
        reasons.append(f"Offline/fallback draft classification ({norm_src}) needs supervisor review")
    if confidence is not None and confidence < threshold:
        reasons.append(f"Low classification confidence ({confidence:.2f} < {threshold:.2f})")

    # 3. Multi-department dependency conflict or hand-off loop
    task_list = list(linked_tasks) if linked_tasks else []
    unique_task_depts = {
        normalize_department_id(getattr(t, "department_id", None))
        for t in task_list
        if getattr(t, "department_id", None)
    }
    if len(task_list) >= 2 or len(unique_task_depts) >= 2:
        reasons.append(f"Multi-department dependency conflict ({len(task_list)} linked tasks)")
    elif secondary_category_id and secondary_category_id.strip().upper() != norm_cat:
        reasons.append(f"Ambiguous dual category ({norm_cat} / {secondary_category_id.strip().upper()})")
    if has_handoff_loop:
        reasons.append("Repeated hand-off loop detected")

    # 4. Citizen dispute or SLA escalation
    if is_disputed:
        reasons.append("Citizen disputed resolution / reopened case")
    if int(escalation_level or 0) >= 1:
        reasons.append(f"SLA escalated (level {int(escalation_level)})")
    elif needs_human_attention and not reasons:
        reasons.append("Flagged for human attention")

    # 5. Doubtful / suspicious E4 repair verification evidence
    if norm_verdict in ("SUSPICIOUS", "NEEDS_MORE_EVIDENCE"):
        reasons.append(f"E4 repair evidence flagged ({norm_verdict})")
    if norm_review in ("REJECTED", "NEEDS_MORE_EVIDENCE"):
        reasons.append(f"E4 evidence review marked {norm_review}")

    if not reasons:
        return False, None
    return True, "; ".join(reasons)


def list_active_department_duty_officers(
    db: Session,
    department_id: Optional[str],
    taluka: Optional[str] = None,
    *,
    strict_taluka: bool = False,
) -> List[User]:
    """Return active, verified DUTY_OFFICER accounts matching the department (alias-aware)."""
    dept_ids = equivalent_department_ids(department_id)
    if not dept_ids:
        return []
    candidates = (
        db.query(User)
        .filter(
            User.role.in_(("DUTY_OFFICER", "OFFICER")),
            User.is_active == True,  # noqa: E712
            User.is_verified == True,  # noqa: E712
            User.department_id.isnot(None),
        )
        .order_by(User.id.asc())
        .all()
    )
    dept_matches = [
        u for u in candidates if normalize_department_id(u.department_id) in dept_ids
    ]
    if taluka and dept_matches:
        tal_norm = taluka.strip().lower()
        tal_matches = [u for u in dept_matches if (u.taluka or "").strip().lower() == tal_norm]
        if strict_taluka:
            return tal_matches
        if tal_matches:
            return tal_matches
    return dept_matches


def pick_least_loaded_duty_officer(
    db: Session,
    department_id: Optional[str],
    taluka: Optional[str] = None,
) -> Optional[User]:
    """Pick the least-loaded active DUTY_OFFICER in the complaint's department."""
    officers = list_active_department_duty_officers(db, department_id, taluka=taluka, strict_taluka=False)
    if not officers:
        return None
    officer_ids = [o.id for o in officers]
    load_rows = (
        db.query(GrievanceTicket.assigned_to_user_id, func.count(GrievanceTicket.grievance_id))
        .filter(
            GrievanceTicket.assigned_to_user_id.in_(officer_ids),
            GrievanceTicket.status.in_(_ACTIVE_OPEN_STATUSES),
        )
        .group_by(GrievanceTicket.assigned_to_user_id)
        .all()
    )
    load_map = {int(uid): int(cnt) for uid, cnt in load_rows if uid is not None}
    return min(officers, key=lambda o: (load_map.get(o.id, 0), o.id))


def pick_department_supervisor(
    db: Session,
    department_id: Optional[str],
    taluka: Optional[str] = None,
) -> Optional[User]:
    """Pick an active, verified SUPERVISOR in the complaint's department (alias-aware)."""
    dept_ids = equivalent_department_ids(department_id)
    if not dept_ids:
        return None
    candidates = (
        db.query(User)
        .filter(
            User.role == "SUPERVISOR",
            User.is_active == True,  # noqa: E712
            User.is_verified == True,  # noqa: E712
            User.department_id.isnot(None),
        )
        .order_by(User.id.asc())
        .all()
    )
    dept_matches = [
        u for u in candidates if normalize_department_id(u.department_id) in dept_ids
    ]
    if not dept_matches:
        return None
    if taluka:
        tal_norm = taluka.strip().lower()
        tal_matches = [u for u in dept_matches if (u.taluka or "").strip().lower() == tal_norm]
        if tal_matches:
            return tal_matches[0]
    return dept_matches[0]


def _user_label(u: User) -> str:
    return u.email or u.name or f"user-{u.id}"


def assign_ticket_on_submit(
    db: Session,
    ticket: GrievanceTicket,
    *,
    linked_tasks: Optional[Iterable] = None,
    confidence: Optional[float] = None,
    draft_source: Optional[str] = None,
    secondary_category_id: Optional[str] = None,
    is_protected: bool = False,
    missing_owner: bool = False,
    now: Optional[datetime] = None,
) -> dict:
    """Apply initial conflict check & department-scoped assignment on ticket submission."""
    ts = now or utcnow()
    has_conflict, reason = evaluate_conflict(
        status=ticket.status or "OPEN",
        department_id=ticket.department_id,
        category_id=ticket.category_id,
        is_protected=is_protected,
        confidence=confidence,
        draft_source=draft_source,
        secondary_category_id=secondary_category_id,
        linked_tasks=linked_tasks,
        escalation_level=int(ticket.escalation_level or 0),
        needs_human_attention=bool(ticket.needs_human_attention),
        missing_owner=missing_owner,
    )
    ticket.has_conflict = bool(has_conflict)
    ticket.conflict_reason = reason

    if has_conflict:
        supervisor = pick_department_supervisor(db, ticket.department_id, ticket.taluka)
        ticket.assigned_role = "SUPERVISOR"
        ticket.assigned_at = ts
        if supervisor is not None:
            ticket.assigned_to_user_id = supervisor.id
            ticket.assigned_officer = _user_label(supervisor)
            create_notification(
                db=db,
                user_id=supervisor.id,
                grievance_id=ticket.grievance_id,
                notif_type="CONFLICT_REVIEW",
                title=f"Conflict Review Required: {ticket.grievance_id}",
                message=f"Routed to your department supervisor queue: {reason}",
            )
            detail = f"Conflict detected ({reason}). Routed to department supervisor {_user_label(supervisor)} ({ticket.department_id})."
        else:
            ticket.assigned_to_user_id = None
            detail = f"Conflict detected ({reason}). Pending assignment by department supervisor ({ticket.department_id})."
        ticket.updated_at = ts
        log_ai_action(
            db=db,
            grievance_id=ticket.grievance_id,
            action_type="AUTO_ROUTED_TO_SUPERVISOR",
            confidence=confidence if confidence is not None else 1.0,
            reasoning=detail,
            actor="ROUTING_ENGINE",
        )
        return {
            "has_conflict": True,
            "conflict_reason": reason,
            "assigned_role": "SUPERVISOR",
            "assigned_to_user_id": ticket.assigned_to_user_id,
            "assigned_officer": ticket.assigned_officer,
        }

    # No conflict -> auto-assign directly to least-loaded active DUTY_OFFICER in the department.
    officer = pick_least_loaded_duty_officer(db, ticket.department_id, ticket.taluka)
    ticket.assigned_role = "DUTY_OFFICER"
    if officer is not None:
        ticket.assigned_to_user_id = officer.id
        ticket.assigned_officer = _user_label(officer)
        ticket.assigned_at = ts
        create_notification(
            db=db,
            user_id=officer.id,
            grievance_id=ticket.grievance_id,
            notif_type="ASSIGNMENT",
            title=f"New Complaint Assigned: {ticket.grievance_id}",
            message=f"Auto-assigned to you ({ticket.department or ticket.department_id}).",
        )
        detail = f"No conflict detected. Auto-assigned directly to duty officer {_user_label(officer)} ({ticket.department_id})."
    else:
        ticket.assigned_to_user_id = None
        ticket.assigned_at = None
        detail = f"No conflict detected, but no active duty officer found for department {ticket.department_id}; left unassigned in department queue."
    ticket.updated_at = ts
    log_ai_action(
        db=db,
        grievance_id=ticket.grievance_id,
        action_type="AUTO_ASSIGNED_TO_DUTY_OFFICER",
        confidence=confidence if confidence is not None else 1.0,
        reasoning=detail,
        actor="ROUTING_ENGINE",
    )
    return {
        "has_conflict": False,
        "conflict_reason": None,
        "assigned_role": "DUTY_OFFICER",
        "assigned_to_user_id": ticket.assigned_to_user_id,
        "assigned_officer": ticket.assigned_officer,
    }


def flag_ticket_conflict(
    db: Session,
    ticket: GrievanceTicket,
    reason: str,
    *,
    actor: str = "SYSTEM",
    route_to_supervisor: bool = True,
    now: Optional[datetime] = None,
) -> Optional[User]:
    """Mark an existing ticket as conflicted and route to its department supervisor (same grievance_id)."""
    ts = now or utcnow()
    ticket.has_conflict = True
    ticket.conflict_reason = _append_reason(ticket.conflict_reason, reason)
    ticket.updated_at = ts

    supervisor = None
    if route_to_supervisor and (ticket.assigned_role != "SUPERVISOR" or ticket.assigned_to_user_id is None):
        supervisor = pick_department_supervisor(db, ticket.department_id, ticket.taluka)
        ticket.assigned_role = "SUPERVISOR"
        ticket.assigned_at = ts
        if supervisor is not None:
            ticket.assigned_to_user_id = supervisor.id
            ticket.assigned_officer = _user_label(supervisor)
            create_notification(
                db=db,
                user_id=supervisor.id,
                grievance_id=ticket.grievance_id,
                notif_type="CONFLICT_REVIEW",
                title=f"Conflict Alert: {ticket.grievance_id}",
                message=f"Routed to your supervisor queue: {mask_pii(reason)}",
            )

    log_ai_action(
        db=db,
        grievance_id=ticket.grievance_id,
        action_type="CONFLICT_FLAGGED",
        confidence=1.0,
        reasoning=f"Conflict flagged ({mask_pii(reason)})."
        + (f" Routed to supervisor {_user_label(supervisor)}." if supervisor else ""),
        actor=actor,
    )
    return supervisor


def get_blocked_duty_officer_ids(ticket: GrievanceTicket) -> List[int]:
    """Return deduplicated list of duty officer user IDs blocked from handling this ticket."""
    out: List[int] = []
    raw = getattr(ticket, "blocked_duty_officer_ids", None)
    if isinstance(raw, list):
        for x in raw:
            try:
                ix = int(x)
                if ix not in out:
                    out.append(ix)
            except (TypeError, ValueError):
                continue
    locked_uid = getattr(ticket, "evidence_locked_for_user_id", None)
    if locked_uid is not None:
        try:
            ix = int(locked_uid)
            if ix not in out:
                out.append(ix)
        except (TypeError, ValueError):
            pass
    return out


def escalate_max_evidence_attempts(
    db: Session,
    ticket: GrievanceTicket,
    offending_user: User,
    *,
    now: Optional[datetime] = None,
) -> Optional[User]:
    """Lock offending duty officer out of ticket after 5 suspicious E4 attempts and escalate to department supervisor."""
    ts = now or utcnow()
    blocked = get_blocked_duty_officer_ids(ticket)
    if offending_user.id not in blocked:
        blocked.append(offending_user.id)
    ticket.blocked_duty_officer_ids = blocked
    ticket.evidence_locked_for_user_id = offending_user.id
    ticket.has_conflict = True
    ticket.conflict_reason = _append_reason(ticket.conflict_reason, "E4_MAX_EVIDENCE_ATTEMPTS_EXCEEDED")
    ticket.needs_human_attention = True
    if ticket.status in ("OPEN", "IN_PROGRESS"):
        ticket.status = "HUMAN_REVIEW"
    ticket.escalation_reason = (
        f"E4_MAX_EVIDENCE_ATTEMPTS_EXCEEDED: Duty officer {_user_label(offending_user)} "
        f"reached {int(ticket.evidence_attempt_count or 0)}/{int(ticket.max_evidence_attempts or 5)} "
        "suspicious repair evidence attempts."
    )
    ticket.escalated_at = ts
    ticket.updated_at = ts

    supervisor = pick_department_supervisor(db, ticket.department_id, ticket.taluka)
    ticket.assigned_role = "SUPERVISOR"
    ticket.assigned_at = ts
    if supervisor is not None:
        ticket.assigned_to_user_id = supervisor.id
        ticket.assigned_officer = _user_label(supervisor)
        create_notification(
            db=db,
            user_id=supervisor.id,
            grievance_id=ticket.grievance_id,
            notif_type="E4_ESCALATION",
            title=f"E4 Escalation (5/5 Failed Attempts): {ticket.grievance_id}",
            message=(
                f"Duty officer {_user_label(offending_user)} exceeded the maximum E4 evidence attempts "
                f"and is blocked from this ticket. Please reassign to another duty officer in {ticket.department_id}."
            ),
        )
    else:
        ticket.assigned_to_user_id = None

    log_ai_action(
        db=db,
        grievance_id=ticket.grievance_id,
        action_type="E4_EVIDENCE_MAX_ATTEMPTS_ESCALATED",
        confidence=1.0,
        reasoning=(
            f"E4_MAX_EVIDENCE_ATTEMPTS_EXCEEDED: officer {_user_label(offending_user)} (id={offending_user.id}) "
            f"blocked after {int(ticket.evidence_attempt_count or 0)}/{int(ticket.max_evidence_attempts or 5)} suspicious uploads. "
            + (f"Escalated to supervisor {_user_label(supervisor)}." if supervisor else "Pending supervisor review.")
        ),
        actor="EVIDENCE_VERIFIER",
    )
    return supervisor


def supervisor_assign_ticket(
    db: Session,
    ticket: GrievanceTicket,
    duty_officer: User,
    actor: User,
    note: str = "",
    now: Optional[datetime] = None,
) -> dict:
    """Assign a ticket (including conflicted cases) to a same-department DUTY_OFFICER."""
    blocked_ids = get_blocked_duty_officer_ids(ticket)
    if duty_officer.id in blocked_ids:
        raise PermissionError(
            "Cannot reassign ticket to this duty officer: officer is blocked after exceeding "
            f"{int(ticket.max_evidence_attempts or 5)} failed E4 evidence attempts."
        )

    ts = now or utcnow()
    prev_assignee = ticket.assigned_officer or "unassigned"
    prev_role = ticket.assigned_role or "UNASSIGNED"

    # Reset active attempt counter when handing off to a new, non-blocked duty officer.
    if ticket.evidence_locked_for_user_id is not None or int(ticket.evidence_attempt_count or 0) > 0:
        ticket.evidence_attempt_count = 0
        ticket.evidence_locked_for_user_id = None

    ticket.assigned_to_user_id = duty_officer.id
    ticket.assigned_role = "DUTY_OFFICER"
    ticket.assigned_officer = _user_label(duty_officer)
    ticket.assigned_at = ts
    ticket.rev = int(ticket.rev or 1) + 1
    ticket.updated_at = ts

    safe_note = mask_pii((note or "").strip())
    create_notification(
        db=db,
        user_id=duty_officer.id,
        grievance_id=ticket.grievance_id,
        notif_type="ASSIGNMENT",
        title=f"Assigned by Supervisor: {ticket.grievance_id}",
        message=(
            f"Assigned to you by {_user_label(actor)}."
            + (f" Note: {safe_note}" if safe_note else "")
        ),
    )

    log_ai_action(
        db=db,
        grievance_id=ticket.grievance_id,
        action_type="SUPERVISOR_ASSIGNED_TO_DUTY_OFFICER",
        confidence=1.0,
        reasoning=(
            f"Assigned by {_user_label(actor)} from {prev_assignee} ({prev_role}) "
            f"to duty officer {_user_label(duty_officer)} ({duty_officer.department_id})."
            + (f" Note: {safe_note}" if safe_note else "")
        ),
        actor=_user_label(actor),
    )
    return {
        "grievance_id": ticket.grievance_id,
        "department_id": ticket.department_id or "",
        "assigned_to_user_id": duty_officer.id,
        "assigned_officer": ticket.assigned_officer,
        "assigned_role": ticket.assigned_role,
        "assigned_at": ticket.assigned_at.isoformat() if ticket.assigned_at else "",
        "has_conflict": bool(ticket.has_conflict),
        "conflict_reason": ticket.conflict_reason,
    }
