"""
Extension 05: Silent Citizens & Poor Connectivity Engine for Sukrut (Runtime Terrors).

Handles:
- Configurable reminder intervals for unanswered follow-up requests (via .env).
- In-app notifications (`InAppNotification`) + `ReminderLog` audit trail.
- Strict non-punitive rule: silence NEVER equals consent or resolution; unanswered
  grievances are NEVER automatically closed or marked RESOLVED.
- Separate handling of urgency vs silence:
  * Emergency / CRITICAL / HIGH priority silent or pending cases escalate promptly.
  * Overdue SLA cases flag `sla_breach_risk` and `needs_human_attention`.
  * Long-silent non-urgent cases escalate for human attention WITHOUT inflating priority to CRITICAL.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents import log_ai_action, mask_pii
from app.database import (
    CategoryMaster,
    EscalationEvent,
    FollowUpMessage,
    GrievanceTicket,
    InAppNotification,
    PolicySnapshot,
    ReminderLog,
    User,
    format_iso,
    utcnow,
)

logger = logging.getLogger(__name__)

_ACTIVE_STATUSES = ("OPEN", "IN_PROGRESS", "HUMAN_REVIEW")
_ESCALATION_OWNERS = ("DUTY_OFFICER", "SUPERVISOR", "SENIOR_OFFICER", "HUMAN_INTERVENTION")


def _get_category_escalation_windows(db: Session, ticket: GrievanceTicket) -> tuple[int, int]:
    """Read (supervisor_hours, senior_hours) from active/ticket PolicySnapshot, falling back to (24, 12)."""
    ver = (ticket.policy_version or "").strip().upper()
    snap = None
    if ver:
        snap = db.query(PolicySnapshot).filter(PolicySnapshot.version_id == ver).first()
    if snap is None:
        snap = db.query(PolicySnapshot).filter(PolicySnapshot.is_active == True).first()  # noqa: E712
    if snap and isinstance(snap.snapshot_json, dict):
        cat_cfg = (snap.snapshot_json.get("categories") or {}).get(ticket.category_id or "")
        if isinstance(cat_cfg, dict):
            try:
                sup_h = max(1, int(cat_cfg.get("sup") or 24))
                sen_h = max(1, int(cat_cfg.get("sen") or 12))
                return sup_h, sen_h
            except (TypeError, ValueError):
                pass
    return 24, 12


def _find_escalation_owners(db: Session, ticket: GrievanceTicket, owner_role: str) -> List[User]:
    """Find eligible active staff user(s) for an escalation target role using existing User/Senior Officer records."""
    if owner_role == "SUPERVISOR":
        q = db.query(User).filter(User.role == "SUPERVISOR", User.is_active == True)  # noqa: E712
        if ticket.department_id:
            dept_matches = q.filter(User.department_id == ticket.department_id).all()
            if dept_matches:
                taluka_matches = [u for u in dept_matches if (u.taluka or "").strip().lower() == (ticket.taluka or "").strip().lower()]
                return taluka_matches or dept_matches
        return q.all()
    if owner_role == "SENIOR_OFFICER":
        q = db.query(User).filter(User.role == "SENIOR_OFFICER", User.is_active == True)  # noqa: E712
        return q.all()
    if owner_role == "HUMAN_INTERVENTION":
        seniors = db.query(User).filter(User.role == "SENIOR_OFFICER", User.is_active == True).all()  # noqa: E712
        if seniors:
            return seniors
        return db.query(User).filter(User.role == "SUPERVISOR", User.is_active == True).all()  # noqa: E712
    return []


def advance_sla_escalation_ladder(
    db: Session,
    ticket: GrievanceTicket,
    now_dt: datetime,
    reason_prefix: str = "OVERDUE_SLA",
    detail_override: Optional[str] = None,
    escalated_by: str = "SYSTEM",
    deadline_base: Optional[datetime] = None,
) -> bool:
    """
    Advance a grievance 1 rung on the 3-level escalation ladder:
      0 (DUTY_OFFICER) -> 1 (SUPERVISOR, +sup_h) -> 2 (SENIOR_OFFICER, +sen_h) -> 3 (HUMAN_INTERVENTION, deadline=None).
    Preserves `prior_sla_deadline`, original `created_at`, previous assignment context,
    notifies newly assigned owner(s), and uses idempotent `trigger_key`.
    """
    cur_lvl = int(ticket.escalation_level or 0)
    if cur_lvl >= 3:
        return False
    next_lvl = min(cur_lvl + 1, 3)
    owner_role = _ESCALATION_OWNERS[next_lvl]
    cycle = int(ticket.repair_cycle or 1)
    trigger_key = f"{reason_prefix}:{ticket.grievance_id}:cycle{cycle}:lvl{next_lvl}"

    sup_h, sen_h = _get_category_escalation_windows(db, ticket)
    base_dt = _to_naive_or_aware(deadline_base or ticket.sla_deadline or now_dt, now_dt) or now_dt
    old_deadline = ticket.sla_deadline
    prev_owner = ticket.assigned_officer or _ESCALATION_OWNERS[cur_lvl]
    if next_lvl == 1:
        new_deadline = base_dt + timedelta(hours=sup_h)
        code = "ESCALATED_SUPERVISOR" if reason_prefix != "DISPUTE_REOPEN" else "DISPUTE_REOPEN"
    elif next_lvl == 2:
        new_deadline = base_dt + timedelta(hours=sen_h)
        code = "ESCALATED_SENIOR" if reason_prefix != "DISPUTE_REOPEN" else "DISPUTE_REOPEN"
    else:
        new_deadline = None
        code = "HUMAN_INTERVENTION"

    target_owners = _find_escalation_owners(db, ticket, owner_role)
    new_owner_name = target_owners[0].name if target_owners else owner_role

    detail = detail_override or (
        f"Missed SLA deadline ({format_iso(old_deadline) or 'N/A'}) escalated from level {cur_lvl} "
        f"({prev_owner}) to level {next_lvl} ({owner_role}: {new_owner_name})."
    )
    did = record_escalation(
        db=db,
        ticket=ticket,
        trigger_key=trigger_key,
        reason_code=code,
        reason_detail=detail,
        escalated_by=escalated_by,
        move_to_human_review=True,
    )
    if not did:
        return False

    ticket.prior_sla_deadline = old_deadline
    ticket.sla_deadline = new_deadline
    ticket.escalation_level = next_lvl
    ticket.escalation_owner_role = owner_role
    ticket.has_conflict = True
    esc_reason = f"SLA escalated to level {next_lvl} ({owner_role})"
    existing_parts = [p.strip() for p in (ticket.conflict_reason or "").split(";") if p.strip()]
    if esc_reason.lower() not in {p.lower() for p in existing_parts}:
        existing_parts.append(esc_reason)
    ticket.conflict_reason = "; ".join(existing_parts)
    if next_lvl in (1, 2) and target_owners:
        ticket.assigned_officer = target_owners[0].name
    ticket.rev = int(ticket.rev or 1) + 1
    if next_lvl == 3:
        ticket.needs_human_attention = True

    notif_title = (
        f"HUMAN_INTERVENTION_REQUIRED: {ticket.grievance_id}"
        if next_lvl == 3
        else f"Escalated to {owner_role}: {ticket.grievance_id}"
    )
    notif_msg = (
        f"{detail} New deadline: {format_iso(new_deadline) or 'Immediate human intervention required'}."
    )
    for owner_user in target_owners:
        create_notification(
            db=db,
            user_id=owner_user.id,
            grievance_id=ticket.grievance_id,
            notif_type="ESCALATION",
            title=notif_title,
            message=notif_msg,
        )
    return True


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default)).strip()))
    except (TypeError, ValueError, AttributeError):
        return default


def get_connectivity_config() -> Dict[str, int]:
    """Read configurable reminder & escalation intervals from environment variables."""
    return {
        "reminder_interval_hours": _env_int("REMINDER_INTERVAL_HOURS", 24),
        "max_reminders_before_escalate": _env_int("MAX_REMINDERS_BEFORE_ESCALATE", 2),
        "urgent_silence_escalate_hours": _env_int("URGENT_SILENCE_ESCALATE_HOURS", 12),
        "general_silence_escalate_hours": _env_int("GENERAL_SILENCE_ESCALATE_HOURS", 72),
    }


def _to_naive_or_aware(dt: Optional[datetime], reference: datetime) -> Optional[datetime]:
    if dt is None:
        return None
    if reference.tzinfo is None and dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    if reference.tzinfo is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def create_notification(
    db: Session,
    user_id: Optional[int],
    grievance_id: str,
    notif_type: str,
    title: str,
    message: str,
) -> Optional[InAppNotification]:
    if not user_id:
        return None
    notif = InAppNotification(
        user_id=user_id,
        grievance_id=grievance_id,
        notif_type=notif_type,
        title=title[:255],
        message=mask_pii(message),
        is_read=False,
        created_at=utcnow(),
    )
    db.add(notif)
    return notif


def record_escalation(
    db: Session,
    ticket: GrievanceTicket,
    trigger_key: str,
    reason_code: str,
    reason_detail: str,
    escalated_by: str = "SYSTEM",
    move_to_human_review: bool = True,
) -> bool:
    """Idempotently record an EscalationEvent (once per trigger_key) without altering original priority."""
    existing = db.query(EscalationEvent).filter(EscalationEvent.trigger_key == trigger_key).first()
    if existing:
        return False

    now = utcnow()
    ev = EscalationEvent(
        grievance_id=ticket.grievance_id,
        trigger_key=trigger_key,
        reason_code=reason_code,
        reason_detail=mask_pii(reason_detail),
        priority_at_trigger=ticket.priority or "MEDIUM",
        escalated_by=escalated_by,
        created_at=now,
    )
    try:
        with db.begin_nested():
            db.add(ev)
            db.flush()
    except IntegrityError:
        return False

    ticket.needs_human_attention = True
    ticket.escalation_reason = mask_pii(reason_detail)
    ticket.escalated_at = now
    if move_to_human_review and ticket.status in ("OPEN", "IN_PROGRESS"):
        ticket.status = "HUMAN_REVIEW"
    ticket.policy_gate_reason = f"Escalated ({reason_code}): {mask_pii(reason_detail)}"
    ticket.updated_at = now

    log_ai_action(
        db=db,
        grievance_id=ticket.grievance_id,
        action_type=f"ESCALATED_{reason_code}",
        confidence=1.0,
        reasoning=reason_detail,
        actor=escalated_by,
    )
    return True


def send_single_reminder(
    db: Session,
    ticket: GrievanceTicket,
    interval_hours: int,
    custom_message: Optional[str] = None,
    sent_at: Optional[datetime] = None,
) -> ReminderLog:
    """Send an in-app reminder notification and persist a ReminderLog row."""
    now = sent_at or utcnow()
    next_num = int(ticket.reminder_count or 0) + 1
    msg = mask_pii(
        custom_message
        or (
            f"Reminder #{next_num} for {ticket.grievance_id}: An officer requested follow-up details. "
            "Your complaint remains open and will NOT be closed without your confirmation."
        )
    )
    log_row = ReminderLog(
        grievance_id=ticket.grievance_id,
        reminder_number=next_num,
        channel="IN_APP",
        status="SENT",
        interval_hours=interval_hours,
        message=msg,
        sent_at=now,
    )
    db.add(log_row)

    ticket.reminder_count = next_num
    ticket.last_reminder_at = now
    ticket.updated_at = now

    create_notification(
        db=db,
        user_id=ticket.citizen_user_id,
        grievance_id=ticket.grievance_id,
        notif_type="REMINDER",
        title=f"Follow-up Reminder #{next_num} ({ticket.grievance_id})",
        message=msg,
    )
    log_ai_action(
        db=db,
        grievance_id=ticket.grievance_id,
        action_type="CITIZEN_REMINDER_SENT",
        confidence=1.0,
        reasoning=f"In-app reminder #{next_num} sent (interval={interval_hours}h). Case remains open; silence never resolves.",
        actor="AI_SYSTEM",
    )
    return log_row


def run_reminder_and_escalation_sweep(
    db: Session,
    simulate_hours_forward: int = 0,
    reminder_interval_hours: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Evaluate all active grievances for:
    1. Due citizen follow-up reminders (configurable interval).
    2. Urgent/safety cases pending or silent past threshold.
    3. Overdue SLA deadlines.
    4. Long-silent cases needing human attention (without marking resolved or inflating priority).
    """
    cfg = get_connectivity_config()
    interval_h = max(1, int(reminder_interval_hours or cfg["reminder_interval_hours"]))
    max_reminders = cfg["max_reminders_before_escalate"]
    urgent_h = cfg["urgent_silence_escalate_hours"]
    general_h = cfg["general_silence_escalate_hours"]

    now = utcnow()
    effective_now = now + timedelta(hours=max(0, int(simulate_hours_forward or 0)))

    active_tickets = (
        db.query(GrievanceTicket)
        .filter(GrievanceTicket.status.in_(_ACTIVE_STATUSES))
        .all()
    )

    reminders_sent: List[str] = []
    escalated_ids: List[str] = []
    overdue_flagged: List[str] = []

    for ticket in active_tickets:
        pri = (ticket.priority or "MEDIUM").upper()
        created_at = _to_naive_or_aware(ticket.created_at, effective_now) or effective_now
        sla_deadline = _to_naive_or_aware(ticket.sla_deadline, effective_now)

        # 1. Check overdue SLA ladder (Duty -> Supervisor -> Senior -> Human Intervention)
        stepped = False
        while (
            int(ticket.escalation_level or 0) < 3
            and sla_deadline is not None
            and effective_now >= sla_deadline
        ):
            if not ticket.sla_breach_risk:
                ticket.sla_breach_risk = True
                overdue_flagged.append(ticket.grievance_id)
            did = advance_sla_escalation_ladder(
                db=db,
                ticket=ticket,
                now_dt=effective_now,
                reason_prefix="OVERDUE_SLA",
                escalated_by="SYSTEM",
                deadline_base=sla_deadline,
            )
            if not did:
                break
            stepped = True
            escalated_ids.append(ticket.grievance_id)
            sla_deadline = _to_naive_or_aware(ticket.sla_deadline, effective_now)
        if not stepped and sla_deadline is not None and effective_now > sla_deadline and not ticket.sla_breach_risk:
            ticket.sla_breach_risk = True
            overdue_flagged.append(ticket.grievance_id)

        # 2. Check urgent / emergency cases waiting too long even without citizen reply
        if pri in ("CRITICAL", "HIGH"):
            age_hours = (effective_now - created_at).total_seconds() / 3600.0
            if age_hours >= urgent_h and not ticket.needs_human_attention:
                code = "EMERGENCY_SAFETY" if pri == "CRITICAL" else "URGENT_PENDING"
                did = record_escalation(
                    db=db,
                    ticket=ticket,
                    trigger_key=f"{code}:{ticket.grievance_id}",
                    reason_code=code,
                    reason_detail=f"{pri} priority complaint pending for {int(age_hours)}h; flagged for urgent human attention.",
                    escalated_by="SYSTEM",
                )
                if did:
                    escalated_ids.append(ticket.grievance_id)

        # 3. Check citizens who never replied to an officer follow-up
        if ticket.awaiting_citizen_reply:
            ref_dt = (
                _to_naive_or_aware(ticket.last_reminder_at, effective_now)
                or _to_naive_or_aware(ticket.citizen_reply_requested_at, effective_now)
                or created_at
            )
            since_last_h = (effective_now - ref_dt).total_seconds() / 3600.0
            req_dt = _to_naive_or_aware(ticket.citizen_reply_requested_at, effective_now) or created_at
            total_silent_h = (effective_now - req_dt).total_seconds() / 3600.0

            if since_last_h >= interval_h and int(ticket.reminder_count or 0) < max_reminders:
                send_single_reminder(db, ticket, interval_h, sent_at=effective_now)
                reminders_sent.append(ticket.grievance_id)

            # Escalate silent urgent cases quickly; escalate general silent cases only after max reminders/threshold
            if pri in ("CRITICAL", "HIGH") and total_silent_h >= urgent_h:
                did = record_escalation(
                    db=db,
                    ticket=ticket,
                    trigger_key=f"SILENT_URGENT:{ticket.grievance_id}",
                    reason_code="SILENT_URGENT",
                    reason_detail=f"{pri} priority case has no citizen response after {int(total_silent_h)}h. Silence is not consent; human intervention required.",
                    escalated_by="SYSTEM",
                )
                if did:
                    escalated_ids.append(ticket.grievance_id)
            elif (
                int(ticket.reminder_count or 0) >= max_reminders
                or total_silent_h >= general_h
            ):
                did = record_escalation(
                    db=db,
                    ticket=ticket,
                    trigger_key=f"SILENT_LONG_WAIT:{ticket.grievance_id}",
                    reason_code="SILENT_LONG_WAIT",
                    reason_detail=f"Citizen has not replied after {ticket.reminder_count} reminder(s) ({int(total_silent_h)}h). Case kept open for human review — never auto-closed.",
                    escalated_by="SYSTEM",
                )
                if did:
                    escalated_ids.append(ticket.grievance_id)

    db.commit()
    return {
        "checked_tickets": len(active_tickets),
        "reminders_sent_count": len(reminders_sent),
        "reminders_sent_to": reminders_sent,
        "escalated_count": len(set(escalated_ids)),
        "escalated_tickets": sorted(set(escalated_ids)),
        "overdue_flagged": overdue_flagged,
        "config": cfg,
        "simulated_hours_forward": int(simulate_hours_forward or 0),
        "checked_at": format_iso(effective_now),
    }


def compute_citizen_display_status(ticket: GrievanceTicket) -> str:
    """Return clear human-friendly citizen status label."""
    if ticket.status == "RESOLVED":
        return "Resolved"
    if ticket.status == "CLOSED":
        return "Closed"
    if ticket.needs_human_attention or ticket.status == "HUMAN_REVIEW":
        return "Requires human attention"
    if ticket.awaiting_citizen_reply:
        return "Awaiting citizen response"
    return "Submitted successfully"
