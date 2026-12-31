"""Global Supervisor & Intelligent Complaint Routing Service.

Architecture:
- SINGLE active Global Supervisor across all departments (department_id = None).
- Department-specific DUTY_OFFICER accounts receive auto-assigned complaints
  when classification is confident, valid, active, policy-aligned, and an
  eligible officer exists (least-loaded load balancing).
- Uncertain, low-confidence, AI-failed, invalid/inactive-department,
  no-available-officer, conflicting, incorrect-assignment, escalated, or
  loop-flagged complaints route to the Global Supervisor with a clear
  `supervisor_queue_category` and `conflict_reason`.
- If no active Global Supervisor exists, complaints stay in a durable pending
  queue (`pending_assignment=True`) and Policy Admins are notified so no
  complaint is ever lost.
- Original grievance_id, created_at, sla_deadline, evidence, and full
  AssignmentHistory are always preserved.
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
from app.database import (
    AssignmentHistory,
    DepartmentDirectory,
    GrievanceTicket,
    User,
    utcnow,
)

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
    "ai_error",
    "ai_timeout",
}
_GENERIC_UNCLASSIFIED_CATEGORIES = {"C028"}  # District Grievance Coordination Cell / catch-all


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


def get_department_info(db: Session, department_id: Optional[str]) -> Tuple[bool, bool, str]:
    """Return (exists, is_active, department_name) for a department_id (alias-aware)."""
    norm = normalize_department_id(department_id)
    if not norm:
        return False, False, ""
    rows = db.query(DepartmentDirectory).filter(DepartmentDirectory.department_id == norm).all()
    if not rows:
        # Check equivalent parent/alias department IDs for Policy V2-V4 cells.
        eq = equivalent_department_ids(norm)
        rows = db.query(DepartmentDirectory).filter(DepartmentDirectory.department_id.in_(eq)).all()
    if not rows:
        return False, False, ""
    any_active = any(bool(getattr(r, "is_active", True)) for r in rows)
    # Match exact department_id row if available for exact name/status
    exact = [r for r in rows if normalize_department_id(r.department_id) == norm]
    if exact:
        any_active = any(bool(getattr(r, "is_active", True)) for r in exact)
        name = exact[0].department_name or norm
    else:
        name = rows[0].department_name or norm
    return True, any_active, name


def is_department_active(db: Session, department_id: Optional[str]) -> bool:
    exists, active, _ = get_department_info(db, department_id)
    return exists and active


def record_assignment_history(
    db: Session,
    *,
    grievance_id: str,
    event_type: str,
    task_id: Optional[str] = None,
    from_department_id: Optional[str] = None,
    to_department_id: Optional[str] = None,
    from_user_id: Optional[int] = None,
    to_user_id: Optional[int] = None,
    from_label: Optional[str] = None,
    to_label: Optional[str] = None,
    actor_user_id: Optional[int] = None,
    actor_role: Optional[str] = None,
    actor_label: Optional[str] = None,
    reason: Optional[str] = None,
    ai_suggested_department_id: Optional[str] = None,
    ai_confidence: Optional[float] = None,
    now: Optional[datetime] = None,
) -> AssignmentHistory:
    row = AssignmentHistory(
        grievance_id=grievance_id,
        task_id=task_id,
        event_type=event_type,
        from_department_id=from_department_id,
        to_department_id=to_department_id,
        from_user_id=from_user_id,
        to_user_id=to_user_id,
        from_label=from_label,
        to_label=to_label,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        actor_label=actor_label,
        reason=mask_pii(reason or "")[:1000] if reason else None,
        ai_suggested_department_id=ai_suggested_department_id,
        ai_confidence=ai_confidence,
        created_at=now or utcnow(),
    )
    db.add(row)
    return row


def _notify_admins_no_supervisor(
    db: Session,
    grievance_id: str,
    reason: str,
) -> None:
    """Durable safety net when no active Global Supervisor exists."""
    admins = (
        db.query(User)
        .filter(
            User.role.in_(("POLICY_ADMIN", "SENIOR_OFFICER")),
            User.is_active == True,  # noqa: E712
        )
        .all()
    )
    for adm in admins:
        create_notification(
            db=db,
            user_id=adm.id,
            grievance_id=grievance_id,
            notif_type="NO_ACTIVE_SUPERVISOR",
            title=f"Pending Manual Assignment (No Global Supervisor): {grievance_id}",
            message=f"No active Global Supervisor exists. Complaint preserved in pending queue: {mask_pii(reason)}",
        )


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
    ai_error: bool = False,
    dept_exists: bool = True,
    dept_active: bool = True,
    unassignable_tasks: int = 0,
    policy_override: bool = False,
) -> Tuple[bool, Optional[str], Optional[str]]:
    """Evaluate all routing triggers and return (has_conflict, conflict_reason, queue_category)."""
    reasons: List[str] = []
    category_tag: Optional[str] = None

    def _set_cat(tag: str) -> None:
        nonlocal category_tag
        if category_tag is None:
            category_tag = tag

    norm_status = (status or "").strip().upper()
    norm_cat = (category_id or "").strip().upper()
    norm_dept = normalize_department_id(department_id)
    norm_src = (draft_source or "").strip().lower()
    norm_verdict = (evidence_verdict or "").strip().upper()
    norm_review = (evidence_review_decision or "").strip().upper()

    # 1. Invalid / Inactive / Missing department owner
    if missing_owner or not norm_dept:
        reasons.append("Missing or unclassified department owner")
        _set_cat("UNCLASSIFIED")
    elif not dept_exists:
        reasons.append(f"Invalid department returned ({norm_dept})")
        _set_cat("INVALID_DEPARTMENT")
    elif not dept_active:
        reasons.append(f"Target department is inactive ({norm_dept})")
        _set_cat("INACTIVE_DEPARTMENT")

    # 2. Sensitive / human-review category
    if is_protected or norm_status == "HUMAN_REVIEW" or norm_cat == "C030":
        reasons.append(f"Human review required ({norm_cat or 'protected category'})")
        _set_cat("MANUAL_REVIEW")

    # 3. AI failure / timeout / fallback classification
    if ai_error or norm_src in ("ai_error", "ai_timeout"):
        reasons.append("AI classification failed or timed out; pending manual assignment")
        _set_cat("AI_FAILURE")
    elif norm_src in _FALLBACK_DRAFT_SOURCES:
        reasons.append(f"Offline/fallback classification ({norm_src}) needs supervisor review")
        _set_cat("AI_FAILURE")

    # 4. Catch-all / ambiguous / low-confidence classification (only when real score exists)
    if norm_cat in _GENERIC_UNCLASSIFIED_CATEGORIES and not policy_override:
        reasons.append(f"Unclassified/general complaint category ({norm_cat})")
        _set_cat("UNCLASSIFIED")

    threshold = get_conflict_confidence_threshold()
    if confidence is not None and not policy_override and confidence < threshold:
        reasons.append(f"Low AI classification confidence ({confidence:.2f} < {threshold:.2f})")
        _set_cat("LOW_CONFIDENCE")

    # 5. Genuine multi-department tasks vs ambiguous dual category
    task_list = list(linked_tasks) if linked_tasks else []
    if len(task_list) >= 2:
        # Clean multi-dept complaints decompose into linked tasks (E3).
        # Only escalate to Global Supervisor if tasks couldn't be assigned or another conflict applies.
        if unassignable_tasks > 0:
            reasons.append(f"{unassignable_tasks} linked department task(s) have no eligible duty officer")
            _set_cat("NO_AVAILABLE_OFFICER")
    elif secondary_category_id and secondary_category_id.strip().upper() != norm_cat:
        reasons.append(f"Ambiguous dual category ({norm_cat} / {secondary_category_id.strip().upper()})")
        _set_cat("DEPT_CONFLICT")

    if has_handoff_loop:
        reasons.append("Repeated hand-off loop detected")
        _set_cat("HANDOFF_LOOP")

    # 6. Citizen dispute or SLA escalation
    if is_disputed:
        reasons.append("Citizen disputed resolution / reopened case")
        _set_cat("CITIZEN_DISPUTE")
    if int(escalation_level or 0) >= 1:
        reasons.append(f"SLA escalated (level {int(escalation_level)})")
        _set_cat("SLA_ESCALATION")
    elif needs_human_attention and not reasons:
        reasons.append("Flagged for human attention")
        _set_cat("MANUAL_REVIEW")

    # 7. Doubtful / suspicious E4 repair verification evidence
    if norm_verdict in ("SUSPICIOUS", "NEEDS_MORE_EVIDENCE"):
        reasons.append(f"E4 repair evidence flagged ({norm_verdict})")
        _set_cat("E4_ESCALATION")
    if norm_review in ("REJECTED", "NEEDS_MORE_EVIDENCE"):
        reasons.append(f"E4 evidence review marked {norm_review}")
        _set_cat("E4_ESCALATION")

    if not reasons:
        return False, None, None
    return True, "; ".join(reasons), category_tag or "MANUAL_REVIEW"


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


def pick_global_supervisor(db: Session) -> Optional[User]:
    """Return the single active verified Global Supervisor (department-independent)."""
    return (
        db.query(User)
        .filter(
            User.role == "SUPERVISOR",
            User.is_active == True,  # noqa: E712
            User.is_verified == True,  # noqa: E712
        )
        .order_by(User.id.asc())
        .first()
    )


def pick_department_supervisor(
    db: Session,
    department_id: Optional[str] = None,
    taluka: Optional[str] = None,
) -> Optional[User]:
    """Backward-compatible helper: delegates to the single Global Supervisor."""
    del department_id, taluka
    return pick_global_supervisor(db)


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
    ai_suggested_department_id: Optional[str] = None,
    ai_suggested_department: Optional[str] = None,
    ai_error: bool = False,
    policy_override: bool = False,
    now: Optional[datetime] = None,
) -> dict:
    """Apply intelligent routing on submission:
    - Confident, valid, active dept with eligible officer -> auto-assign directly to DUTY_OFFICER.
    - Anything uncertain/invalid/inactive/unavailable/conflicted -> route to Global Supervisor
      (or durable pending queue + Admin notification if no active Global Supervisor exists).
    """
    ts = now or utcnow()
    task_list = list(linked_tasks) if linked_tasks else []
    unassignable_tasks = sum(
        1
        for tk in task_list
        if getattr(tk, "status", "") != "BLOCKED" and getattr(tk, "assigned_officer_id", None) is None
    )

    # Record AI recommendation honestly (never invent confidence!).
    ticket.ai_suggested_department_id = normalize_department_id(ai_suggested_department_id) or ticket.department_id
    ticket.ai_suggested_department = ai_suggested_department or ticket.department
    ticket.ai_confidence = float(confidence) if confidence is not None else None

    dept_exists, dept_active, _ = get_department_info(db, ticket.department_id)
    if ai_suggested_department_id and not policy_override:
        ai_exists, ai_active, _ = get_department_info(db, ai_suggested_department_id)
        if not ai_exists:
            dept_exists = False
        elif not ai_active:
            dept_active = False

    has_conflict, reason, queue_cat = evaluate_conflict(
        status=ticket.status or "OPEN",
        department_id=ticket.department_id,
        category_id=ticket.category_id,
        is_protected=is_protected,
        confidence=confidence,
        draft_source=draft_source,
        secondary_category_id=secondary_category_id,
        linked_tasks=task_list,
        escalation_level=int(ticket.escalation_level or 0),
        needs_human_attention=bool(ticket.needs_human_attention),
        missing_owner=missing_owner,
        ai_error=ai_error,
        dept_exists=dept_exists,
        dept_active=dept_active,
        unassignable_tasks=unassignable_tasks,
        policy_override=policy_override,
    )

    # If no conflict yet, check officer availability for clean single-dept assignment.
    officer = None
    if not has_conflict:
        officer = pick_least_loaded_duty_officer(db, ticket.department_id, ticket.taluka)
        if officer is None:
            has_conflict = True
            queue_cat = "NO_AVAILABLE_OFFICER"
            reason = f"No active duty officer available in department {ticket.department or ticket.department_id}"

    ticket.has_conflict = bool(has_conflict)
    ticket.conflict_reason = reason
    ticket.supervisor_queue_category = queue_cat

    if has_conflict:
        supervisor = pick_global_supervisor(db)
        ticket.assigned_role = "SUPERVISOR"
        ticket.assigned_at = ts
        ticket.pending_assignment = True
        if supervisor is not None:
            ticket.assigned_to_user_id = supervisor.id
            ticket.assigned_officer = _user_label(supervisor)
            ticket.routing_source = "PENDING_MANUAL"
            create_notification(
                db=db,
                user_id=supervisor.id,
                grievance_id=ticket.grievance_id,
                notif_type="CONFLICT_REVIEW",
                title=f"Manual Assignment Required: {ticket.grievance_id}",
                message=f"[{queue_cat}] {reason}",
            )
            detail = (
                f"[{queue_cat}] {reason}. Routed to Global Supervisor {_user_label(supervisor)} "
                f"(original dept={ticket.department_id})."
            )
            hist_event = "ROUTED_TO_SUPERVISOR"
        else:
            ticket.assigned_to_user_id = None
            ticket.assigned_officer = "Pending Global Supervisor"
            ticket.routing_source = "PENDING_ADMIN_NO_SUPERVISOR"
            _notify_admins_no_supervisor(db, ticket.grievance_id, reason or queue_cat or "Pending review")
            detail = (
                f"[{queue_cat}] {reason}. No active Global Supervisor exists — preserved in durable "
                "pending-review queue and Policy Admin notified."
            )
            hist_event = "PENDING_NO_SUPERVISOR"

        ticket.updated_at = ts
        record_assignment_history(
            db,
            grievance_id=ticket.grievance_id,
            event_type=hist_event,
            to_department_id=ticket.department_id,
            to_user_id=ticket.assigned_to_user_id,
            to_label=ticket.assigned_officer,
            actor_role="ROUTING_ENGINE",
            actor_label="ROUTING_ENGINE",
            reason=detail,
            ai_suggested_department_id=ticket.ai_suggested_department_id,
            ai_confidence=ticket.ai_confidence,
            now=ts,
        )
        log_ai_action(
            db=db,
            grievance_id=ticket.grievance_id,
            action_type="AUTO_ROUTED_TO_SUPERVISOR",
            confidence=confidence if confidence is not None else 0.0,
            reasoning=detail,
            actor="ROUTING_ENGINE",
        )
        return {
            "has_conflict": True,
            "conflict_reason": reason,
            "supervisor_queue_category": queue_cat,
            "pending_assignment": True,
            "routing_source": ticket.routing_source,
            "assigned_role": "SUPERVISOR",
            "assigned_to_user_id": ticket.assigned_to_user_id,
            "assigned_officer": ticket.assigned_officer,
        }

    # Confident, valid, active dept + eligible officer -> auto-assign directly to DUTY_OFFICER!
    ticket.assigned_role = "DUTY_OFFICER"
    ticket.assigned_to_user_id = officer.id
    ticket.assigned_officer = _user_label(officer)
    ticket.assigned_at = ts
    ticket.pending_assignment = False
    ticket.routing_source = "POLICY_OVERRIDE" if policy_override else "AI_AUTO"
    ticket.updated_at = ts

    create_notification(
        db=db,
        user_id=officer.id,
        grievance_id=ticket.grievance_id,
        notif_type="ASSIGNMENT",
        title=f"New Complaint Assigned: {ticket.grievance_id}",
        message=f"Auto-assigned to you ({ticket.department or ticket.department_id}).",
    )
    detail = (
        f"{'Policy override' if policy_override else 'Confident AI routing'}: auto-assigned directly to "
        f"duty officer {_user_label(officer)} ({ticket.department_id})."
        + (f" ({len(task_list)} linked dept tasks created)" if len(task_list) >= 2 else "")
    )
    record_assignment_history(
        db,
        grievance_id=ticket.grievance_id,
        event_type="AUTO_ASSIGNED",
        to_department_id=ticket.department_id,
        to_user_id=officer.id,
        to_label=ticket.assigned_officer,
        actor_role="ROUTING_ENGINE",
        actor_label="ROUTING_ENGINE",
        reason=detail,
        ai_suggested_department_id=ticket.ai_suggested_department_id,
        ai_confidence=ticket.ai_confidence,
        now=ts,
    )
    log_ai_action(
        db=db,
        grievance_id=ticket.grievance_id,
        action_type="AUTO_ASSIGNED_TO_DUTY_OFFICER",
        confidence=confidence if confidence is not None else 0.0,
        reasoning=detail,
        actor="ROUTING_ENGINE",
    )
    return {
        "has_conflict": False,
        "conflict_reason": None,
        "supervisor_queue_category": None,
        "pending_assignment": False,
        "routing_source": ticket.routing_source,
        "assigned_role": "DUTY_OFFICER",
        "assigned_to_user_id": officer.id,
        "assigned_officer": ticket.assigned_officer,
    }


def flag_ticket_conflict(
    db: Session,
    ticket: GrievanceTicket,
    reason: str,
    *,
    actor: str = "SYSTEM",
    queue_category: str = "DEPT_CONFLICT",
    route_to_supervisor: bool = True,
    now: Optional[datetime] = None,
) -> Optional[User]:
    """Mark an existing ticket as conflicted and route to the Global Supervisor (same grievance_id)."""
    ts = now or utcnow()
    prev_user_id = ticket.assigned_to_user_id
    prev_label = ticket.assigned_officer
    prev_dept = ticket.department_id

    ticket.has_conflict = True
    ticket.conflict_reason = _append_reason(ticket.conflict_reason, reason)
    ticket.supervisor_queue_category = queue_category
    ticket.pending_assignment = bool(route_to_supervisor)
    ticket.updated_at = ts

    supervisor = None
    if route_to_supervisor and (ticket.assigned_role != "SUPERVISOR" or ticket.assigned_to_user_id is None):
        supervisor = pick_global_supervisor(db)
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
                message=f"[{queue_category}] {mask_pii(reason)}",
            )
        else:
            ticket.assigned_to_user_id = None
            ticket.assigned_officer = "Pending Global Supervisor"
            _notify_admins_no_supervisor(db, ticket.grievance_id, reason)

    record_assignment_history(
        db,
        grievance_id=ticket.grievance_id,
        event_type="INCORRECT_ASSIGNMENT_REPORTED" if queue_category == "INCORRECT_ASSIGNMENT" else "ROUTED_TO_SUPERVISOR",
        from_department_id=prev_dept,
        to_department_id=ticket.department_id,
        from_user_id=prev_user_id,
        to_user_id=ticket.assigned_to_user_id,
        from_label=prev_label,
        to_label=ticket.assigned_officer,
        actor_label=actor,
        reason=f"[{queue_category}] {reason}",
        now=ts,
    )
    log_ai_action(
        db=db,
        grievance_id=ticket.grievance_id,
        action_type="CONFLICT_FLAGGED",
        confidence=1.0,
        reasoning=f"Conflict flagged [{queue_category}] ({mask_pii(reason)})."
        + (f" Routed to Global Supervisor {_user_label(supervisor)}." if supervisor else " Pending Global Supervisor."),
        actor=actor,
    )
    return supervisor


def report_incorrect_assignment(
    db: Session,
    ticket: GrievanceTicket,
    duty_officer: User,
    reason: str,
    *,
    now: Optional[datetime] = None,
) -> Optional[User]:
    """Allow a Duty Officer to report an incorrect assignment and escalate ownership to Global Supervisor."""
    safe_reason = mask_pii((reason or "").strip())
    return flag_ticket_conflict(
        db=db,
        ticket=ticket,
        reason=f"Incorrect assignment reported by {_user_label(duty_officer)} ({duty_officer.department_id}): {safe_reason}",
        actor=_user_label(duty_officer),
        queue_category="INCORRECT_ASSIGNMENT",
        route_to_supervisor=True,
        now=now,
    )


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
    """Lock offending duty officer out of ticket after 5 suspicious E4 attempts and escalate to Global Supervisor."""
    ts = now or utcnow()
    blocked = get_blocked_duty_officer_ids(ticket)
    if offending_user.id not in blocked:
        blocked.append(offending_user.id)
    ticket.blocked_duty_officer_ids = blocked
    ticket.evidence_locked_for_user_id = offending_user.id
    ticket.has_conflict = True
    ticket.conflict_reason = _append_reason(ticket.conflict_reason, "E4_MAX_EVIDENCE_ATTEMPTS_EXCEEDED")
    ticket.supervisor_queue_category = "E4_ESCALATION"
    ticket.pending_assignment = True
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

    supervisor = pick_global_supervisor(db)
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
                f"Duty officer {_user_label(offending_user)} exceeded maximum E4 evidence attempts "
                f"and is blocked from this ticket. Please reassign to another duty officer."
            ),
        )
    else:
        ticket.assigned_to_user_id = None
        ticket.assigned_officer = "Pending Global Supervisor"
        _notify_admins_no_supervisor(db, ticket.grievance_id, ticket.escalation_reason)

    record_assignment_history(
        db,
        grievance_id=ticket.grievance_id,
        event_type="E4_MAX_ATTEMPTS_ESCALATED",
        from_department_id=ticket.department_id,
        to_department_id=ticket.department_id,
        from_user_id=offending_user.id,
        to_user_id=ticket.assigned_to_user_id,
        from_label=_user_label(offending_user),
        to_label=ticket.assigned_officer,
        actor_role="EVIDENCE_VERIFIER",
        actor_label="EVIDENCE_VERIFIER",
        reason=ticket.escalation_reason,
        now=ts,
    )
    log_ai_action(
        db=db,
        grievance_id=ticket.grievance_id,
        action_type="E4_EVIDENCE_MAX_ATTEMPTS_ESCALATED",
        confidence=1.0,
        reasoning=(
            f"E4_MAX_EVIDENCE_ATTEMPTS_EXCEEDED: officer {_user_label(offending_user)} (id={offending_user.id}) "
            f"blocked after {int(ticket.evidence_attempt_count or 0)}/{int(ticket.max_evidence_attempts or 5)} suspicious uploads. "
            + (f"Escalated to Global Supervisor {_user_label(supervisor)}." if supervisor else "Pending Global Supervisor.")
        ),
        actor="EVIDENCE_VERIFIER",
    )
    return supervisor


def supervisor_assign_ticket(
    db: Session,
    ticket: GrievanceTicket,
    duty_officer: User,
    actor: User,
    *,
    target_department_id: Optional[str] = None,
    note: str = "",
    expected_rev: Optional[int] = None,
    now: Optional[datetime] = None,
) -> dict:
    """Assign or reassign a ticket to an eligible DUTY_OFFICER in the chosen valid active department.

    Preserves original grievance_id, created_at, sla_deadline, evidence, and assignment history.
    """
    if expected_rev is not None and int(ticket.rev or 1) != int(expected_rev):
        raise ValueError(
            f"CONFLICT_STALE_REV: Complaint {ticket.grievance_id} was already updated "
            f"(expected rev {expected_rev}, current rev {int(ticket.rev or 1)}). Please refresh."
        )

    eff_dept_id = normalize_department_id(target_department_id or ticket.department_id or duty_officer.department_id)
    dept_exists, dept_active, dept_name = get_department_info(db, eff_dept_id)
    if not dept_exists:
        raise LookupError(f"Department '{eff_dept_id}' does not exist.")
    if not dept_active:
        raise LookupError(f"Department '{eff_dept_id}' is currently inactive and cannot receive assignments.")

    if not duty_officer.department_id or not departments_match(duty_officer.department_id, eff_dept_id):
        raise PermissionError(
            f"Department mismatch: officer belongs to {duty_officer.department_id or 'none'}, "
            f"selected department is {eff_dept_id}."
        )

    blocked_ids = get_blocked_duty_officer_ids(ticket)
    if duty_officer.id in blocked_ids:
        raise PermissionError(
            "Cannot reassign ticket to this duty officer: officer is blocked after exceeding "
            f"{int(ticket.max_evidence_attempts or 5)} failed E4 evidence attempts."
        )

    ts = now or utcnow()
    prev_dept_id = ticket.department_id
    prev_user_id = ticket.assigned_to_user_id
    prev_assignee = ticket.assigned_officer or "unassigned"
    prev_role = ticket.assigned_role or "UNASSIGNED"
    prior_do_assigned = (
        db.query(AssignmentHistory.id)
        .filter(
            AssignmentHistory.grievance_id == ticket.grievance_id,
            AssignmentHistory.event_type.in_(("AUTO_ASSIGNED", "MANUAL_ASSIGNED", "REASSIGNED")),
            AssignmentHistory.to_user_id.isnot(None),
            AssignmentHistory.to_user_id != duty_officer.id,
        )
        .first()
        is not None
    )
    is_reassign = bool(
        (prev_user_id is not None and prev_role == "DUTY_OFFICER" and prev_user_id != duty_officer.id)
        or prior_do_assigned
    )

    # Reset active attempt counter when handing off to a new, non-blocked duty officer.
    if ticket.evidence_locked_for_user_id is not None or int(ticket.evidence_attempt_count or 0) > 0:
        ticket.evidence_attempt_count = 0
        ticket.evidence_locked_for_user_id = None

    ticket.department_id = eff_dept_id
    ticket.department = dept_name or ticket.department
    ticket.assigned_to_user_id = duty_officer.id
    ticket.assigned_role = "DUTY_OFFICER"
    ticket.assigned_officer = _user_label(duty_officer)
    ticket.assigned_at = ts
    ticket.pending_assignment = False
    ticket.routing_source = "MANUAL_SUPERVISOR"
    if ticket.supervisor_queue_category in (
        "UNCLASSIFIED", "LOW_CONFIDENCE", "AI_FAILURE", "INVALID_DEPARTMENT",
        "INACTIVE_DEPARTMENT", "NO_AVAILABLE_OFFICER", "INCORRECT_ASSIGNMENT",
        "DEPT_CONFLICT", "POLICY_CONFLICT", "MANUAL_REVIEW", "E4_ESCALATION",
    ):
        ticket.supervisor_queue_category = None
        ticket.has_conflict = False
    ticket.rev = int(ticket.rev or 1) + 1
    ticket.updated_at = ts

    safe_note = mask_pii((note or "").strip())
    create_notification(
        db=db,
        user_id=duty_officer.id,
        grievance_id=ticket.grievance_id,
        notif_type="ASSIGNMENT",
        title=f"{'Reassigned' if is_reassign else 'Assigned'} by Global Supervisor: {ticket.grievance_id}",
        message=(
            f"Assigned to you ({dept_name}) by {_user_label(actor)}."
            + (f" Note: {safe_note}" if safe_note else "")
        ),
    )
    if is_reassign and prev_user_id:
        create_notification(
            db=db,
            user_id=prev_user_id,
            grievance_id=ticket.grievance_id,
            notif_type="REASSIGNED_AWAY",
            title=f"Complaint Reassigned: {ticket.grievance_id}",
            message=f"Reassigned by Global Supervisor {_user_label(actor)} to {dept_name}."
            + (f" Note: {safe_note}" if safe_note else ""),
        )

    record_assignment_history(
        db,
        grievance_id=ticket.grievance_id,
        event_type="REASSIGNED" if is_reassign else "MANUAL_ASSIGNED",
        from_department_id=prev_dept_id,
        to_department_id=eff_dept_id,
        from_user_id=prev_user_id,
        to_user_id=duty_officer.id,
        from_label=prev_assignee,
        to_label=ticket.assigned_officer,
        actor_user_id=actor.id,
        actor_role=actor.role,
        actor_label=_user_label(actor),
        reason=safe_note or f"Assigned to {_user_label(duty_officer)} ({eff_dept_id})",
        ai_suggested_department_id=ticket.ai_suggested_department_id,
        ai_confidence=ticket.ai_confidence,
        now=ts,
    )
    log_ai_action(
        db=db,
        grievance_id=ticket.grievance_id,
        action_type="SUPERVISOR_ASSIGNED_TO_DUTY_OFFICER",
        confidence=1.0,
        reasoning=(
            f"Assigned by {_user_label(actor)} from {prev_assignee} ({prev_role}, dept={prev_dept_id}) "
            f"to duty officer {_user_label(duty_officer)} ({eff_dept_id})."
            + (f" Note: {safe_note}" if safe_note else "")
        ),
        actor=_user_label(actor),
    )
    return {
        "grievance_id": ticket.grievance_id,
        "department_id": ticket.department_id or "",
        "department": ticket.department or "",
        "assigned_to_user_id": duty_officer.id,
        "assigned_officer": ticket.assigned_officer,
        "assigned_role": ticket.assigned_role,
        "assigned_at": ticket.assigned_at.isoformat() if ticket.assigned_at else "",
        "has_conflict": bool(ticket.has_conflict),
        "conflict_reason": ticket.conflict_reason,
        "pending_assignment": bool(ticket.pending_assignment),
        "routing_source": ticket.routing_source or "MANUAL_SUPERVISOR",
        "rev": int(ticket.rev or 1),
    }
