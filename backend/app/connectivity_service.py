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
    EscalationEvent,
    FollowUpMessage,
    GrievanceTicket,
    InAppNotification,
    ReminderLog,
    format_iso,
    utcnow,
)

logger = logging.getLogger(__name__)

_ACTIVE_STATUSES = ("OPEN", "IN_PROGRESS", "HUMAN_REVIEW")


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
) -> ReminderLog:
    """Send an in-app reminder notification and persist a ReminderLog row."""
    now = utcnow()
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

        # 1. Check overdue SLA
        if sla_deadline is not None and effective_now > sla_deadline:
            if not ticket.sla_breach_risk:
                ticket.sla_breach_risk = True
                overdue_flagged.append(ticket.grievance_id)
            did = record_escalation(
                db=db,
                ticket=ticket,
                trigger_key=f"OVERDUE_SLA:{ticket.grievance_id}:{format_iso(ticket.sla_deadline) or 'none'}",
                reason_code="OVERDUE_SLA",
                reason_detail=f"SLA deadline passed for {pri} priority grievance; human review required.",
                escalated_by="SYSTEM",
            )
            if did:
                escalated_ids.append(ticket.grievance_id)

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
                send_single_reminder(db, ticket, interval_h)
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
