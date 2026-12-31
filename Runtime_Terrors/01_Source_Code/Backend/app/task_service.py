"""
Extension 03: Department Dependencies & Hand-off Loops Engine.

Provides:
- Multi-department linked tasks under one parent grievance.
- Directed Acyclic Graph (DAG) prerequisite scheduling with DFS cycle prevention.
- Automatic READY <-> BLOCKED transitions when prerequisites complete.
- Immutable task status history & department transfer history.
- Configurable unchanged-task hand-off loop detection (A -> B -> A) with automatic
  transfer lock and Senior Officer escalation ownership.
- Mandatory-task closure gate preventing premature grievance resolution/closure.
- Isolated synthetic DEMO A and DEMO B generators (never polluting production `grievances`).
"""
from __future__ import annotations

import logging
import os
import re
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents import log_ai_action, mask_pii
from app.connectivity_service import create_notification
from app.database import (
    DepartmentDirectory,
    DepartmentTask,
    GrievanceTicket,
    TaskDependency,
    TaskEscalation,
    TaskStatusHistory,
    TaskTransferHistory,
    User,
    format_iso,
    utcnow,
)

logger = logging.getLogger(__name__)

VALID_TASK_STATUSES = {
    "PENDING", "READY", "IN_PROGRESS", "BLOCKED", "ON_HOLD", "PENDING_VERIFICATION", "COMPLETED", "REJECTED", "ESCALATED"
}
TERMINAL_OR_DONE = {"COMPLETED"}


def get_loop_threshold() -> int:
    try:
        return max(2, int(os.getenv("TASK_LOOP_THRESHOLD", "2").strip()))
    except (TypeError, ValueError, AttributeError):
        return 2


def resolve_department(db: Session, department_id: str, fallback_name: Optional[str] = None) -> Tuple[str, str]:
    did = (department_id or "").strip().upper()
    if not did:
        raise ValueError("A responsible department_id is required.")
    row = db.query(DepartmentDirectory).filter(DepartmentDirectory.department_id == did).first()
    if row and row.department_name:
        return did, row.department_name
    fallback_map = {
        "D001": "Road Maintenance / Public Works Department",
        "D002": "Water Supply Department",
        "D003": "Sanitation Department",
        "D005": "Electricity Distribution Department",
        "D021": "Road Inspection Cell",
        "D022": "Water Operations Cell",
        "D023": "Drainage Operations Cell",
        "D026": "Health Facility Inspection Cell",
    }
    return did, (fallback_name or fallback_map.get(did) or f"Department {did}")


def _record_status_change(
    db: Session,
    task: DepartmentTask,
    from_status: Optional[str],
    to_status: str,
    actor_id: Optional[int],
    actor_name: str,
    reason: str = "",
    event_type: str = "STATUS_CHANGED",
) -> None:
    db.add(
        TaskStatusHistory(
            task_id=task.task_id,
            grievance_id=task.grievance_id,
            event_type=event_type[:48],
            from_status=from_status,
            to_status=to_status,
            changed_by_id=actor_id,
            changed_by_name=actor_name or "SYSTEM",
            reason=mask_pii(reason or ""),
            created_at=utcnow(),
        )
    )


def is_task_verified_complete(task: DepartmentTask) -> bool:
    """Return True strictly when a task is BOTH COMPLETED and verification_status == VERIFIED."""
    return (task.status == "COMPLETED") and ((task.verification_status or "UNVERIFIED") == "VERIFIED")


def get_incomplete_prerequisites(db: Session, task_id: str) -> List[Dict[str, Any]]:
    deps = db.query(TaskDependency).filter(TaskDependency.task_id == task_id).all()
    if not deps:
        return []
    parent_ids = [d.depends_on_task_id for d in deps]
    parents = db.query(DepartmentTask).filter(DepartmentTask.task_id.in_(parent_ids)).all()
    parent_map = {p.task_id: p for p in parents}
    blockers: List[Dict[str, Any]] = []
    for pid in parent_ids:
        p = parent_map.get(pid)
        if p and not is_task_verified_complete(p):
            blockers.append({
                "task_id": p.task_id,
                "title": p.title,
                "department_id": p.department_id,
                "department_name": p.department_name,
                "status": p.status,
                "verification_status": p.verification_status or "UNVERIFIED",
                "assigned_officer_name": p.assigned_officer_name,
            })
    return blockers


def get_all_prerequisites(db: Session, task_id: str) -> List[Dict[str, Any]]:
    deps = db.query(TaskDependency).filter(TaskDependency.task_id == task_id).all()
    if not deps:
        return []
    parent_ids = [d.depends_on_task_id for d in deps]
    parents = db.query(DepartmentTask).filter(DepartmentTask.task_id.in_(parent_ids)).all()
    return [
        {
            "task_id": p.task_id,
            "title": p.title,
            "department_id": p.department_id,
            "department_name": p.department_name,
            "status": p.status,
            "verification_status": p.verification_status or "UNVERIFIED",
        }
        for p in parents
    ]


def would_create_cycle(db: Session, child_task_id: str, parent_task_id: str) -> bool:
    """Return True if adding edge (child_task_id depends_on parent_task_id) creates a cycle."""
    if child_task_id == parent_task_id:
        return True
    visited: set[str] = set()
    stack = [parent_task_id]
    while stack:
        cur = stack.pop()
        if cur == child_task_id:
            return True
        if cur in visited:
            continue
        visited.add(cur)
        for dep in db.query(TaskDependency).filter(TaskDependency.task_id == cur).all():
            stack.append(dep.depends_on_task_id)
    return False


def add_dependency(
    db: Session,
    task: DepartmentTask,
    depends_on_task_id: str,
    actor_id: Optional[int],
    actor_name: str,
) -> TaskDependency:
    prereq = db.query(DepartmentTask).filter(DepartmentTask.task_id == depends_on_task_id).first()
    if not prereq:
        raise ValueError(f"Prerequisite task '{depends_on_task_id}' not found.")
    if prereq.grievance_id != task.grievance_id:
        raise ValueError("Dependencies can only link tasks under the same grievance.")
    existing = (
        db.query(TaskDependency)
        .filter(TaskDependency.task_id == task.task_id, TaskDependency.depends_on_task_id == depends_on_task_id)
        .first()
    )
    if existing:
        raise ValueError("This dependency already exists.")
    if would_create_cycle(db, task.task_id, depends_on_task_id):
        raise ValueError(
            f"Circular dependency rejected: '{task.task_id}' cannot depend on '{depends_on_task_id}'."
        )

    edge = TaskDependency(task_id=task.task_id, depends_on_task_id=depends_on_task_id, created_at=utcnow())
    db.add(edge)
    db.flush()

    if not is_task_verified_complete(prereq) and task.status in ("PENDING", "READY"):
        prev = task.status
        task.status = "BLOCKED"
        task.updated_at = utcnow()
        _record_status_change(
            db, task, prev, "BLOCKED", actor_id, actor_name,
            f"Blocked waiting for prerequisite {prereq.task_id} ({prereq.department_name}) to be completed and verified.",
            event_type="DEPENDENCY_BLOCKED",
        )
    return edge


def _assign_and_notify_task_officer(
    db: Session,
    task: DepartmentTask,
    taluka: Optional[str],
    now: datetime,
    reason: str,
    event_type: str = "TASK_AUTO_ASSIGNED",
) -> Optional[User]:
    """Assign least-loaded eligible Duty Officer to an actionable task and notify exactly once.

    If no officer is available for this department, mark ONLY this task pending_assignment
    and notify the Global Supervisor (never blocking other parallel tasks).
    """
    from app.routing_service import pick_global_supervisor, pick_least_loaded_duty_officer, record_assignment_history

    matched_officer = pick_least_loaded_duty_officer(db, task.department_id, taluka)
    if matched_officer is not None:
        task.assigned_officer_id = matched_officer.id
        task.assigned_officer_name = matched_officer.name or matched_officer.email or f"user-{matched_officer.id}"
        task.assigned_at = task.assigned_at or now
        task.pending_assignment = False
        if task.assignment_notified_at is None:
            task.assignment_notified_at = now
            create_notification(
                db=db,
                user_id=matched_officer.id,
                grievance_id=task.grievance_id,
                notif_type="TASK_ASSIGNED",
                title=f"New Task Assigned: {task.task_id} ({task.department_id})",
                message=f"{task.title} — {reason}",
            )
        record_assignment_history(
            db,
            grievance_id=task.grievance_id,
            task_id=task.task_id,
            event_type=event_type,
            to_department_id=task.department_id,
            to_user_id=matched_officer.id,
            to_label=task.assigned_officer_name,
            actor_role="ROUTING_ENGINE",
            actor_label="ROUTING_ENGINE",
            reason=reason,
            now=now,
        )
        return matched_officer

    # No active duty officer in this department -> route ONLY this task to Global Supervisor.
    task.assigned_officer_id = None
    task.assigned_officer_name = "Pending Global Supervisor Assignment"
    task.pending_assignment = True
    gs = pick_global_supervisor(db)
    if gs is not None and task.assignment_notified_at is None:
        task.assignment_notified_at = now
        create_notification(
            db=db,
            user_id=gs.id,
            grievance_id=task.grievance_id,
            notif_type="TASK_NO_OFFICER",
            title=f"Manual Task Assignment Needed: {task.task_id}",
            message=f"No active Duty Officer in {task.department_name} ({task.department_id}) for '{task.title}'.",
        )
    record_assignment_history(
        db,
        grievance_id=task.grievance_id,
        task_id=task.task_id,
        event_type="TASK_PENDING_NO_OFFICER",
        to_department_id=task.department_id,
        to_user_id=(gs.id if gs else None),
        to_label=(gs.name if gs else "Pending Global Supervisor"),
        actor_role="ROUTING_ENGINE",
        actor_label="ROUTING_ENGINE",
        reason=f"No active Duty Officer in {task.department_id}; routed task {task.task_id} to Global Supervisor.",
        now=now,
    )
    return None


def _try_unlock_single_task(
    db: Session,
    child: DepartmentTask,
    trigger_label: str,
    actor_id: Optional[int],
    actor_name: str,
    now: datetime,
) -> bool:
    """Unlock one BLOCKED/PENDING task iff ALL prereqs are COMPLETED+VERIFIED AND readiness is satisfied."""
    if child.status not in ("BLOCKED", "PENDING"):
        return False
    remaining = get_incomplete_prerequisites(db, child.task_id)
    if remaining:
        return False

    # Readiness gate: keep BLOCKED until mandatory physical condition (e.g. 'Road is dry and safe') is confirmed.
    if child.readiness_condition and not bool(child.readiness_confirmed):
        already_logged = (
            db.query(TaskStatusHistory.id)
            .filter(
                TaskStatusHistory.task_id == child.task_id,
                TaskStatusHistory.event_type == "READINESS_PENDING",
            )
            .first()
            is not None
        )
        if not already_logged:
            _record_status_change(
                db, child, child.status, child.status, actor_id, actor_name,
                f"All prerequisite tasks verified ({trigger_label}); waiting for readiness confirmation: {child.readiness_condition}.",
                event_type="READINESS_PENDING",
            )
            try:
                from app.routing_service import pick_global_supervisor
                gs = pick_global_supervisor(db)
                if gs is not None:
                    create_notification(
                        db=db,
                        user_id=gs.id,
                        grievance_id=child.grievance_id,
                        notif_type="READINESS_CONFIRMATION_REQUIRED",
                        title=f"Confirm Readiness: {child.task_id}",
                        message=f"All prerequisites done. Confirm '{child.readiness_condition}' to unlock {child.department_name}.",
                    )
            except Exception:
                pass
        return False

    # Atomic compare-and-swap guarantees exactly-once unlock under concurrent completion of T1 & T2!
    prev = child.status
    prior_dl = format_iso(child.deadline) if child.deadline else "unset"
    rows = (
        db.query(DepartmentTask)
        .filter(
            DepartmentTask.task_id == child.task_id,
            DepartmentTask.status.in_(["BLOCKED", "PENDING"]),
        )
        .update(
            {
                "status": "READY",
                "unlocked_at": now,
                "updated_at": now,
            },
            synchronize_session=False,
        )
    )
    if rows != 1:
        return False

    db.expire(child)
    child = db.query(DepartmentTask).filter(DepartmentTask.task_id == child.task_id).first()
    if child is None:
        return False

    _record_status_change(
        db, child, prev, "READY", actor_id, actor_name,
        f"All prerequisites completed and verified (unlocked by {trigger_label}).",
        event_type="TASK_UNLOCKED",
    )
    if child.data_scope == "PRODUCTION":
        log_ai_action(
            db=db,
            grievance_id=child.grievance_id,
            action_type="TASK_UNLOCKED",
            confidence=1.0,
            reasoning=f"Task {child.task_id} automatically unlocked (BLOCKED -> READY) after {trigger_label}.",
            actor="AI_SYSTEM",
        )
    if child.relative_deadline_hours:
        child.deadline = now + timedelta(hours=int(child.relative_deadline_hours))
        _record_status_change(
            db, child, "READY", "READY", actor_id, actor_name,
            f"Relative SLA deadline recalculated ({child.relative_deadline_hours}h from unlock; prior={prior_dl}, new={format_iso(child.deadline)}).",
            event_type="DEADLINE_RECALCULATED",
        )
        if child.data_scope == "PRODUCTION":
            log_ai_action(
                db=db,
                grievance_id=child.grievance_id,
                action_type="TASK_DEADLINE_RECALCULATED",
                confidence=1.0,
                reasoning=f"Task {child.task_id} relative deadline set to {child.relative_deadline_hours}h from unlock ({format_iso(child.deadline)}; prior={prior_dl}).",
                actor="AI_SYSTEM",
            )

    # Auto-assign eligible Duty Officer ONLY now that the task is unlocked (if not already assigned).
    if child.assigned_officer_id is None and child.data_scope == "PRODUCTION":
        ticket = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == child.grievance_id).first()
        taluka = ticket.taluka if ticket else None
        _assign_and_notify_task_officer(
            db, child, taluka, now,
            f"Unlocked after {trigger_label}; ready for {child.department_name} action.",
            event_type="TASK_UNLOCKED_ASSIGNED",
        )
    elif child.assigned_officer_id is not None and child.assignment_notified_at is None:
        child.assignment_notified_at = now
        create_notification(
            db=db,
            user_id=child.assigned_officer_id,
            grievance_id=child.grievance_id,
            notif_type="TASK_UNLOCKED",
            title=f"Task Unlocked: {child.task_id}",
            message=f"{child.title} is now READY (unlocked by {trigger_label}).",
        )
    return True


def unlock_dependent_tasks(
    db: Session,
    completed_task_id: str,
    actor_id: Optional[int],
    actor_name: str,
) -> List[str]:
    """Check all child tasks depending on `completed_task_id`; unlock atomically when ALL prereqs & readiness pass."""
    child_edges = db.query(TaskDependency).filter(TaskDependency.depends_on_task_id == completed_task_id).all()
    unlocked: List[str] = []
    now = utcnow()
    for edge in child_edges:
        child = db.query(DepartmentTask).filter(DepartmentTask.task_id == edge.task_id).first()
        if not child:
            continue
        if _try_unlock_single_task(db, child, completed_task_id, actor_id, actor_name, now):
            unlocked.append(child.task_id)
    return unlocked


def confirm_task_readiness(
    db: Session,
    task: DepartmentTask,
    actor: User,
    notes: str = "",
) -> Tuple[DepartmentTask, bool]:
    """Confirm physical readiness condition (e.g. 'Road is dry and safe') and unlock if all prereqs are done."""
    if not task.readiness_condition:
        raise ValueError(f"Task {task.task_id} does not have a pending readiness condition.")
    if task.readiness_confirmed:
        return task, False

    now = utcnow()
    safe_notes = mask_pii((notes or "").strip())
    task.readiness_confirmed = True
    task.readiness_confirmed_by_id = actor.id
    task.readiness_confirmed_by_name = actor.name or actor.email or f"user-{actor.id}"
    task.readiness_confirmed_at = now
    task.updated_at = now
    _record_status_change(
        db, task, task.status, task.status, actor.id, task.readiness_confirmed_by_name,
        f"Readiness condition confirmed ('{task.readiness_condition}'). {safe_notes}".strip(),
        event_type="READINESS_CONFIRMED",
    )
    db.flush()
    unlocked = _try_unlock_single_task(
        db, task, f"readiness confirmation ({task.readiness_condition})", actor.id, task.readiness_confirmed_by_name, now
    )
    if task.data_scope == "PRODUCTION":
        log_ai_action(
            db=db,
            grievance_id=task.grievance_id,
            action_type="TASK_READINESS_CONFIRMED",
            confidence=1.0,
            reasoning=f"Readiness confirmed for {task.task_id} by {task.readiness_confirmed_by_name}; unlocked={unlocked}.",
            actor="HUMAN_OFFICER",
        )
    db.commit()
    db.refresh(task)
    return task, unlocked


def reopen_department_task(
    db: Session,
    task: DepartmentTask,
    actor: User,
    reason: str,
) -> Dict[str, Any]:
    """Reopen a completed task and recalculate affected dependents WITHOUT erasing prior evidence or history."""
    safe_reason = mask_pii((reason or "").strip())
    if len(safe_reason) < 3:
        raise ValueError("A reopen reason (at least 3 characters) is required.")
    now = utcnow()
    prev_status = task.status
    task.status = "IN_PROGRESS"
    task.verification_status = "REJECTED"
    task.verification_reason = f"Reopened: {safe_reason}"
    task.needs_review = False
    task.updated_at = now
    _record_status_change(
        db, task, prev_status, "IN_PROGRESS", actor.id, actor.name,
        f"Prerequisite task reopened by {actor.name}: {safe_reason}. Prior evidence preserved.",
        event_type="TASK_REOPENED",
    )
    if task.assigned_officer_id:
        create_notification(
            db=db,
            user_id=task.assigned_officer_id,
            grievance_id=task.grievance_id,
            notif_type="TASK_REOPENED",
            title=f"Task Reopened: {task.task_id}",
            message=f"{task.title} was reopened: {safe_reason}",
        )

    # Recalculate direct & transitive downstream dependents (BFS).
    reblocked: List[str] = []
    flagged_review: List[str] = []
    queue = [task.task_id]
    seen = {task.task_id}
    while queue:
        cur_id = queue.pop(0)
        for edge in db.query(TaskDependency).filter(TaskDependency.depends_on_task_id == cur_id).all():
            dep = db.query(DepartmentTask).filter(DepartmentTask.task_id == edge.task_id).first()
            if not dep or dep.task_id in seen:
                continue
            seen.add(dep.task_id)
            if dep.status in ("READY", "PENDING"):
                old_s = dep.status
                dep.status = "BLOCKED"
                dep.updated_at = now
                reblocked.append(dep.task_id)
                _record_status_change(
                    db, dep, old_s, "BLOCKED", actor.id, actor.name,
                    f"Re-blocked because prerequisite {task.task_id} was reopened.",
                    event_type="DEPENDENCY_REBLOCKED",
                )
                if dep.assigned_officer_id:
                    create_notification(
                        db=db,
                        user_id=dep.assigned_officer_id,
                        grievance_id=dep.grievance_id,
                        notif_type="TASK_REBLOCKED",
                        title=f"Task Blocked: {dep.task_id}",
                        message=f"Paused because prerequisite {task.task_id} was reopened.",
                    )
            elif dep.status in ("IN_PROGRESS", "PENDING_VERIFICATION", "COMPLETED"):
                # Preserve existing work & evidence; flag for supervisor/officer review!
                dep.needs_review = True
                dep.updated_at = now
                flagged_review.append(dep.task_id)
                _record_status_change(
                    db, dep, dep.status, dep.status, actor.id, actor.name,
                    f"Flagged for review because prerequisite {task.task_id} was reopened. Existing work/evidence preserved.",
                    event_type="DEPENDENT_FLAGGED_FOR_REVIEW",
                )
                if dep.assigned_officer_id:
                    create_notification(
                        db=db,
                        user_id=dep.assigned_officer_id,
                        grievance_id=dep.grievance_id,
                        notif_type="TASK_NEEDS_REVIEW",
                        title=f"Review Required: {dep.task_id}",
                        message=f"Prerequisite {task.task_id} was reopened; review your work on {dep.task_id}.",
                    )
            queue.append(dep.task_id)

    parent = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == task.grievance_id).first()
    if parent and parent.status in ("RESOLVED", "CLOSED", "OPEN"):
        parent.status = "IN_PROGRESS"
        parent.resolved_at = None
        parent.updated_at = now
        parent.rev = int(parent.rev or 1) + 1

    if task.data_scope == "PRODUCTION":
        log_ai_action(
            db=db,
            grievance_id=task.grievance_id,
            action_type="TASK_REOPENED_CASCADE",
            confidence=1.0,
            reasoning=f"Task {task.task_id} reopened by {actor.name}. Re-blocked={reblocked}, flagged_review={flagged_review}.",
            actor="HUMAN_OFFICER",
        )
    db.commit()
    db.refresh(task)
    return {
        "task": serialize_task(db, task),
        "reblocked_tasks": reblocked,
        "flagged_for_review_tasks": flagged_review,
    }


def compute_grievance_task_progress(db: Session, grievance_id: str) -> Dict[str, Any]:
    """Compute exact mandatory child-task completion progress for a parent grievance."""
    tasks = (
        db.query(DepartmentTask)
        .filter(DepartmentTask.grievance_id == grievance_id)
        .all()
    )
    if not tasks:
        return {
            "is_multi_department": False,
            "total_tasks": 0,
            "total_mandatory_tasks": 0,
            "completed_mandatory_tasks": 0,
            "progress_percent": 0,
            "all_mandatory_completed": True,
            "any_needs_review": False,
            "eligible_for_closure": True,
        }
    mandatory = [t for t in tasks if t.is_mandatory]
    total_m = len(mandatory)
    done_m = sum(1 for t in mandatory if is_task_verified_complete(t))
    any_review = any(bool(t.needs_review) for t in mandatory)
    pct = int(round((done_m / total_m) * 100)) if total_m > 0 else 100
    all_done = total_m == done_m
    return {
        "is_multi_department": len(tasks) >= 2,
        "total_tasks": len(tasks),
        "total_mandatory_tasks": total_m,
        "completed_mandatory_tasks": done_m,
        "progress_percent": pct,
        "all_mandatory_completed": all_done,
        "any_needs_review": any_review,
        "eligible_for_closure": all_done and not any_review,
    }


def get_incomplete_mandatory_tasks(db: Session, grievance_id: str) -> List[DepartmentTask]:
    return (
        db.query(DepartmentTask)
        .filter(
            DepartmentTask.grievance_id == grievance_id,
            DepartmentTask.is_mandatory == True,  # noqa: E712
            (DepartmentTask.status != "COMPLETED") | (DepartmentTask.verification_status != "VERIFIED"),
        )
        .all()
    )


def _find_senior_officer(db: Session, district: Optional[str] = None) -> Tuple[Optional[int], str]:
    q = db.query(User).filter(User.role == "SENIOR_OFFICER", User.is_active == True, User.is_verified == True)  # noqa: E712
    if district:
        matched = q.filter(User.district.ilike(district.strip())).order_by(User.id.asc()).first()
        if matched:
            return matched.id, matched.name
    senior = q.order_by(User.id.asc()).first()
    if senior:
        return senior.id, senior.name
    return None, "Senior Officer (Escalation Desk)"


def detect_unchanged_handoff_loop(
    db: Session,
    task_id: str,
    from_dept: str,
    to_dept: str,
    meaningful_progress: bool,
) -> Tuple[bool, List[str], int, List[TaskTransferHistory]]:
    """
    Detect repeated transfers of the same unchanged task between departments (e.g. A -> B -> A).
    Legitimate transfers with `meaningful_progress=True` break the unchanged chain.
    """
    if meaningful_progress:
        return False, [], 0, []

    threshold = get_loop_threshold()
    history = (
        db.query(TaskTransferHistory)
        .filter(TaskTransferHistory.task_id == task_id)
        .order_by(TaskTransferHistory.id.desc())
        .all()
    )
    unchanged_chain: List[TaskTransferHistory] = []
    for row in history:
        if row.meaningful_progress:
            break
        unchanged_chain.append(row)
    unchanged_chain.reverse()

    # Build ordered department trail including this new proposed transfer
    trail: List[str] = []
    if unchanged_chain:
        trail.append(unchanged_chain[0].from_department_id)
        for row in unchanged_chain:
            trail.append(row.to_department_id)
    else:
        trail.append(from_dept)
    trail.append(to_dept)

    unchanged_count = len(unchanged_chain) + 1
    prior_depts = set(trail[:-1])
    revisited = to_dept in prior_depts
    depts_involved = sorted(set(trail))

    is_loop = revisited and unchanged_count >= threshold
    return is_loop, depts_involved, unchanged_count, unchanged_chain


def transfer_task(
    db: Session,
    task: DepartmentTask,
    to_department_id: str,
    reason: str,
    actor_id: Optional[int],
    actor_name: str,
    to_officer_id: Optional[int] = None,
    to_officer_name: Optional[str] = None,
    progress_notes: str = "",
    meaningful_progress: bool = False,
) -> Dict[str, Any]:
    """Transfer a task with immutable history and automatic unchanged-task loop detection."""
    if task.transfer_blocked:
        raise RuntimeError(
            f"Transfers are locked for task {task.task_id} due to a detected hand-off loop. "
            "Senior Officer intervention is required."
        )
    if task.status == "COMPLETED":
        raise ValueError("Cannot transfer a completed task.")

    to_did, to_dname = resolve_department(db, to_department_id)
    from_did, from_dname = task.department_id, task.department_name
    if to_did == from_did:
        raise ValueError("Destination department must differ from the current department.")

    safe_reason = mask_pii((reason or "").strip())
    safe_notes = mask_pii((progress_notes or "").strip())
    has_prog = bool(meaningful_progress and safe_notes)

    is_loop, depts_involved, unchanged_count, prior_chain = detect_unchanged_handoff_loop(
        db=db,
        task_id=task.task_id,
        from_dept=from_did,
        to_dept=to_did,
        meaningful_progress=has_prog,
    )

    now = utcnow()
    transfer_row = TaskTransferHistory(
        task_id=task.task_id,
        grievance_id=task.grievance_id,
        from_department_id=from_did,
        from_department_name=from_dname,
        to_department_id=to_did,
        to_department_name=to_dname,
        from_officer_id=task.assigned_officer_id,
        from_officer_name=task.assigned_officer_name,
        to_officer_id=to_officer_id,
        to_officer_name=to_officer_name,
        transferred_by_id=actor_id,
        transferred_by_name=actor_name,
        reason=safe_reason,
        progress_notes=safe_notes,
        meaningful_progress=has_prog,
        contributed_to_loop=is_loop,
        created_at=now,
    )
    db.add(transfer_row)
    db.flush()

    escalation_row: Optional[TaskEscalation] = None
    if is_loop:
        # Mark prior unchanged chain transfers as loop contributors
        for prev_row in prior_chain:
            prev_row.contributed_to_loop = True

        ticket_row = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == task.grievance_id).first()
        district = "Nanded"
        if ticket_row and ticket_row.citizen_user_id:
            cit_u = db.query(User).filter(User.id == ticket_row.citizen_user_id).first()
            if cit_u and cit_u.district:
                district = cit_u.district
        senior_id, senior_name = _find_senior_officer(db, district=district)
        prev_status = task.status
        task.status = "ESCALATED"
        task.loop_flagged = True
        task.transfer_blocked = True
        task.escalation_owner_id = senior_id
        task.escalation_owner_name = senior_name
        task.department_id = to_did
        task.department_name = to_dname
        task.assigned_officer_id = to_officer_id
        task.assigned_officer_name = to_officer_name
        task.updated_at = now

        _record_status_change(
            db, task, prev_status, "ESCALATED", actor_id, actor_name,
            f"Unchanged A->B->A hand-off loop detected across {', '.join(depts_involved)} ({unchanged_count} transfers). Transfers locked; assigned to {senior_name}.",
            event_type="HANDOFF_LOOP_DETECTED",
        )
        escalation_row = TaskEscalation(
            task_id=task.task_id,
            grievance_id=task.grievance_id,
            trigger_key=f"LOOP:{task.task_id}:{transfer_row.id}",
            reason_code="HANDOFF_LOOP",
            reason_detail=(
                f"Detected repeated unchanged-task transfer loop ({unchanged_count} transfers) "
                f"involving departments {', '.join(depts_involved)}. Further automatic transfers blocked."
            ),
            departments_involved_json=depts_involved,
            transfer_count=unchanged_count,
            escalation_owner_id=senior_id,
            escalation_owner_name=senior_name,
            status="OPEN",
            created_at=now,
        )
        db.add(escalation_row)

        if senior_id:
            create_notification(
                db=db,
                user_id=senior_id,
                grievance_id=task.grievance_id,
                notif_type="ESCALATION",
                title=f"Hand-off Loop Alert: {task.task_id}",
                message=escalation_row.reason_detail,
            )

        if task.data_scope == "PRODUCTION":
            parent_ticket = (
                db.query(GrievanceTicket)
                .filter(GrievanceTicket.grievance_id == task.grievance_id)
                .first()
            )
            if parent_ticket:
                parent_ticket.has_conflict = True
                parent_ticket.supervisor_queue_category = "HANDOFF_LOOP"
                loop_msg = f"Hand-off loop detected on task {task.task_id} ({' -> '.join(depts_involved)})"
                parts = [p.strip() for p in (parent_ticket.conflict_reason or "").split(";") if p.strip()]
                if loop_msg.lower() not in {p.lower() for p in parts}:
                    parts.append(loop_msg)
                parent_ticket.conflict_reason = "; ".join(parts)
                parent_ticket.updated_at = now
                try:
                    from app.routing_service import pick_global_supervisor
                    gs = pick_global_supervisor(db)
                    if gs and gs.id != senior_id:
                        create_notification(
                            db=db,
                            user_id=gs.id,
                            grievance_id=task.grievance_id,
                            notif_type="HANDOFF_LOOP",
                            title=f"Hand-off Loop Alert: {task.task_id}",
                            message=escalation_row.reason_detail,
                        )
                except Exception:
                    pass
            log_ai_action(
                db=db,
                grievance_id=task.grievance_id,
                action_type="TASK_HANDOFF_LOOP_ESCALATED",
                confidence=1.0,
                reasoning=escalation_row.reason_detail,
                actor="AI_SYSTEM",
            )
    else:
        task.department_id = to_did
        task.department_name = to_dname
        task.assigned_officer_id = to_officer_id
        task.assigned_officer_name = to_officer_name
        task.has_meaningful_progress = has_prog
        if safe_notes:
            task.progress_notes = safe_notes
        task.updated_at = now
        _record_status_change(
            db, task, from_did, to_did, actor_id, actor_name,
            f"Transferred {from_did} -> {to_did} (meaningful_progress={has_prog}). Reason: {safe_reason}",
            event_type="TASK_TRANSFERRED",
        )
        if task.data_scope == "PRODUCTION":
            log_ai_action(
                db=db,
                grievance_id=task.grievance_id,
                action_type="TASK_TRANSFERRED",
                confidence=1.0,
                reasoning=f"Task {task.task_id} transferred {from_did} -> {to_did} (meaningful_progress={has_prog}). Reason: {safe_reason}",
                actor="HUMAN_OFFICER",
            )

    db.commit()
    db.refresh(task)
    if escalation_row:
        db.refresh(escalation_row)
    return {
        "task_id": task.task_id,
        "loop_detected": is_loop,
        "transfer_blocked": bool(task.transfer_blocked),
        "status": task.status,
        "department_id": task.department_id,
        "department_name": task.department_name,
        "escalation_owner_name": task.escalation_owner_name,
        "departments_involved": depts_involved,
        "transfer_count": unchanged_count if is_loop else len(prior_chain) + 1,
        "escalation_id": escalation_row.id if escalation_row else None,
    }


def resolve_loop_escalation(
    db: Session,
    task: DepartmentTask,
    assigned_department_id: str,
    assigned_officer_name: str,
    decision: str,
    override_reason: str,
    senior_user: User,
    assigned_officer_id: Optional[int] = None,
    resume_status: Optional[str] = None,
) -> DepartmentTask:
    """Senior officer resolves an escalated loop, assigns owner, logs override, and resumes task."""
    did, dname = resolve_department(db, assigned_department_id)
    now = utcnow()
    prev_status = task.status

    blockers = get_incomplete_prerequisites(db, task.task_id)
    target_status = (resume_status or "").upper().strip() or ("BLOCKED" if blockers else "READY")
    if target_status == "READY" and blockers:
        target_status = "BLOCKED"
    if target_status not in ("READY", "IN_PROGRESS", "BLOCKED", "ON_HOLD"):
        target_status = "BLOCKED" if blockers else "READY"

    safe_decision = mask_pii(decision.strip())
    safe_override = mask_pii(override_reason.strip())

    task.department_id = did
    task.department_name = dname
    task.assigned_officer_id = assigned_officer_id
    task.assigned_officer_name = mask_pii(assigned_officer_name.strip())
    task.transfer_blocked = False
    task.loop_flagged = False
    task.has_meaningful_progress = True
    task.status = target_status
    task.escalation_owner_id = None
    task.escalation_owner_name = None
    task.updated_at = now

    _record_status_change(
        db, task, prev_status, target_status, senior_user.id, senior_user.name,
        f"Senior officer resolved loop & assigned {dname} ({task.assigned_officer_name}). Decision: {safe_decision}. Override: {safe_override}",
        event_type="SENIOR_INTERVENTION",
    )

    open_escs = (
        db.query(TaskEscalation)
        .filter(TaskEscalation.task_id == task.task_id, TaskEscalation.status == "OPEN")
        .all()
    )
    for esc_row in open_escs:
        esc_row.status = "RESOLVED"
        esc_row.resolution_decision = safe_decision
        esc_row.assigned_department_id = did
        esc_row.assigned_officer_name = task.assigned_officer_name
        esc_row.override_reason = safe_override
        esc_row.resolved_by_id = senior_user.id
        esc_row.resolved_at = now

    latest_transfer = (
        db.query(TaskTransferHistory)
        .filter(TaskTransferHistory.task_id == task.task_id)
        .order_by(TaskTransferHistory.id.desc())
        .first()
    )
    if latest_transfer:
        latest_transfer.senior_decision = f"{safe_decision} (Assigned: {dname} / {task.assigned_officer_name})"

    if task.data_scope == "PRODUCTION":
        log_ai_action(
            db=db,
            grievance_id=task.grievance_id,
            action_type="TASK_LOOP_RESOLVED",
            confidence=1.0,
            reasoning=f"Senior Officer {senior_user.name} resolved loop on {task.task_id}, assigned {did}/{task.assigned_officer_name}.",
            actor="HUMAN_OFFICER",
        )

    db.commit()
    db.refresh(task)
    return task


def verify_department_task(
    db: Session,
    task: DepartmentTask,
    reviewer: User,
    verified: bool = True,
    verification_notes: str = "",
) -> Tuple[DepartmentTask, List[str]]:
    """
    Concurrency-safe, authorized verification step confirming task completion and unlocking blocked dependents.
    Enforces atomic state transition (PENDING_VERIFICATION / COMPLETED-unverified -> VERIFIED or REJECTED).
    """
    dialect_name = getattr(getattr(db, "bind", None), "dialect", None)
    if getattr(dialect_name, "name", "") == "postgresql":
        task = (
            db.query(DepartmentTask)
            .filter(DepartmentTask.task_id == task.task_id)
            .with_for_update()
            .first()
        ) or task

    if task.transfer_blocked:
        raise RuntimeError(
            "Task is ESCALATED in a hand-off loop; Senior Officer must resolve ownership first."
        )
    if is_task_verified_complete(task):
        raise RuntimeError("Task is already verified and completed.")
    if task.submitted_for_verification_by_id and task.submitted_for_verification_by_id == reviewer.id and reviewer.role != "SENIOR_OFFICER":
        raise PermissionError("Submitting officer cannot self-verify their own work; independent verifier required.")
    if (task.verification_status or "UNVERIFIED") not in ("PENDING_VERIFICATION", "UNVERIFIED", "REJECTED") and task.status not in ("PENDING_VERIFICATION", "COMPLETED", "IN_PROGRESS", "READY"):
        raise RuntimeError(f"Task cannot be verified from state {task.status}/{task.verification_status}.")
    if not verified and not (verification_notes or "").strip():
        raise ValueError("A rejection reason is required when rejecting task verification.")

    blockers = get_incomplete_prerequisites(db, task.task_id)
    if blockers:
        names = ", ".join(f"{b['task_id']} ({b['department_name']}: {b['status']}/{b['verification_status']})" for b in blockers)
        raise RuntimeError(f"Task {task.task_id} is BLOCKED waiting for prerequisite task(s): {names}")

    now = utcnow()
    prev_status = task.status
    safe_notes = mask_pii((verification_notes or "").strip())
    unlocked: List[str] = []

    if verified:
        # Atomic compare-and-swap prevents concurrent double-verification races
        updated_rows = (
            db.query(DepartmentTask)
            .filter(
                DepartmentTask.task_id == task.task_id,
                DepartmentTask.verification_status != "VERIFIED",
            )
            .update(
                {
                    "status": "COMPLETED",
                    "verification_status": "VERIFIED",
                    "verification_reason": safe_notes or "Verified complete.",
                    "verified_by_id": reviewer.id,
                    "verified_by_name": reviewer.name,
                    "verified_at": now,
                    "completed_at": task.completed_at or now,
                    "has_meaningful_progress": True,
                    "completion_remarks": safe_notes or task.completion_remarks or "",
                    "updated_at": now,
                },
                synchronize_session=False,
            )
        )
        if updated_rows != 1:
            db.rollback()
            raise RuntimeError("Task is already verified and completed (concurrent update detected).")
        db.expire(task)
        task = db.query(DepartmentTask).filter(DepartmentTask.task_id == task.task_id).first()
        unlocked = unlock_dependent_tasks(db, task.task_id, reviewer.id, reviewer.name)
        _record_status_change(
            db, task, prev_status, "COMPLETED", reviewer.id, reviewer.name,
            safe_notes or f"Repair verified by {reviewer.name}; marked COMPLETED & VERIFIED.",
            event_type="VERIFICATION_APPROVED",
        )
        if task.data_scope == "PRODUCTION":
            log_ai_action(
                db=db,
                grievance_id=task.grievance_id,
                action_type="TASK_VERIFIED_COMPLETED",
                confidence=1.0,
                reasoning=f"Task {task.task_id} verified COMPLETED by {reviewer.name}. Unlocked: {unlocked or 'none'}.",
                actor="HUMAN_OFFICER",
            )
    else:
        task.status = "IN_PROGRESS"
        task.verification_status = "REJECTED"
        task.verification_reason = safe_notes
        task.verified_by_id = reviewer.id
        task.verified_by_name = reviewer.name
        task.verified_at = now
        task.updated_at = now
        _record_status_change(
            db, task, prev_status, "IN_PROGRESS", reviewer.id, reviewer.name,
            f"Verification rejected by {reviewer.name}: {safe_notes}",
            event_type="VERIFICATION_REJECTED",
        )
        if task.data_scope == "PRODUCTION":
            log_ai_action(
                db=db,
                grievance_id=task.grievance_id,
                action_type="TASK_VERIFICATION_REJECTED",
                confidence=1.0,
                reasoning=f"Verification rejected on {task.task_id} by {reviewer.name}: {safe_notes}",
                actor="HUMAN_OFFICER",
            )

    db.commit()
    db.refresh(task)
    return task, unlocked


def _remaining_info(dl: Optional[datetime], rel_hours: Optional[int], status: str, now: datetime) -> Tuple[Optional[int], str]:
    if dl is None:
        if rel_hours and status == "BLOCKED":
            return None, f"Starts on dependency verification ({rel_hours}h SLA)"
        return None, "Not scheduled"
    dl_cmp = dl.replace(tzinfo=None)
    now_cmp = now.replace(tzinfo=None)
    diff = int((dl_cmp - now_cmp).total_seconds())
    if status == "COMPLETED":
        return 0, "Completed"
    if diff < 0:
        over = abs(diff)
        return 0, f"Overdue by {over // 3600}h {(over % 3600) // 60}m"
    return diff, f"{diff // 3600}h {(diff % 3600) // 60}m left"


def serialize_task(db: Session, task: DepartmentTask) -> Dict[str, Any]:
    blockers = get_incomplete_prerequisites(db, task.task_id)
    prereqs = get_all_prerequisites(db, task.task_id)
    transfers = (
        db.query(TaskTransferHistory)
        .filter(TaskTransferHistory.task_id == task.task_id)
        .order_by(TaskTransferHistory.id.asc())
        .all()
    )
    now = utcnow()
    dl = task.deadline
    overdue = False
    if dl is not None and not is_task_verified_complete(task):
        dl_cmp = dl.replace(tzinfo=None)
        now_cmp = now.replace(tzinfo=None)
        overdue = dl_cmp < now_cmp
    rem_sec, rem_label = _remaining_info(dl, task.relative_deadline_hours, task.status, now)

    if child_blockers := get_incomplete_prerequisites(db, task.task_id):
        pass
    is_loop = bool(task.loop_flagged or task.status == "ESCALATED")
    from app.database import Attachment, EvidenceSubmission
    ev_cnt = (
        db.query(EvidenceSubmission.evidence_id).filter(EvidenceSubmission.task_id == task.task_id).count()
        + db.query(Attachment.attachment_id).filter(Attachment.task_id == task.task_id).count()
    )
    return {
        "task_id": task.task_id,
        "grievance_id": task.grievance_id,
        "data_scope": task.data_scope,
        "title": task.title,
        "description": task.description or "",
        "department_id": task.department_id,
        "department_name": task.department_name,
        "assigned_officer_id": task.assigned_officer_id,
        "assigned_officer_name": task.assigned_officer_name,
        "priority": task.priority,
        "is_mandatory": bool(task.is_mandatory),
        "status": task.status,
        "loop_status": "HANDOFF_LOOP_DETECTED" if is_loop else None,
        "verification_status": task.verification_status or "UNVERIFIED",
        "verification_reason": task.verification_reason or "",
        "verified_by_id": task.verified_by_id,
        "verified_by_name": task.verified_by_name,
        "verified_at": format_iso(task.verified_at),
        "has_meaningful_progress": bool(task.has_meaningful_progress),
        "progress_notes": task.progress_notes or "",
        "transfer_blocked": bool(task.transfer_blocked),
        "loop_flagged": bool(task.loop_flagged),
        "escalation_owner_id": task.escalation_owner_id,
        "escalation_owner_name": task.escalation_owner_name,
        "deadline": format_iso(task.deadline),
        "relative_deadline_hours": task.relative_deadline_hours,
        "remaining_seconds": rem_sec,
        "remaining_time_label": rem_label,
        "overdue": overdue,
        "completed_at": format_iso(task.completed_at),
        "completion_remarks": task.completion_remarks or "",
        "readiness_condition": task.readiness_condition,
        "readiness_confirmed": bool(task.readiness_confirmed),
        "readiness_confirmed_by_name": task.readiness_confirmed_by_name,
        "readiness_confirmed_at": format_iso(task.readiness_confirmed_at),
        "needs_review": bool(task.needs_review),
        "pending_assignment": bool(task.pending_assignment),
        "assigned_at": format_iso(task.assigned_at),
        "unlocked_at": format_iso(task.unlocked_at),
        "evidence_count": ev_cnt,
        "dependencies": prereqs,
        "blocked_by": blockers,
        "transfer_count": len(transfers),
        "created_at": format_iso(task.created_at),
        "updated_at": format_iso(task.updated_at),
    }


def serialize_citizen_task(db: Session, task: DepartmentTask) -> Dict[str, Any]:
    """Citizen-safe coordination summary without exposing internal officer personal contacts."""
    full = serialize_task(db, task)
    if full["status"] == "COMPLETED" and full["verification_status"] == "VERIFIED":
        progress = "Work completed and verified."
    elif full["status"] == "COMPLETED" or full["status"] == "PENDING_VERIFICATION":
        progress = "Repair work completed; waiting for verification."
    elif full["verification_status"] == "REJECTED":
        progress = "Verification returned for rework by department."
    elif full["status"] == "BLOCKED":
        wait_parts = [f"{b['department_name']} ({b['status']})" for b in full["blocked_by"]]
        if full.get("readiness_condition") and not full.get("readiness_confirmed"):
            wait_parts.append(f"readiness: {full['readiness_condition']}")
        wait_names = ", ".join(wait_parts) or "prerequisite task"
        progress = f"Waiting for {wait_names} before starting."
    elif full["loop_status"] == "HANDOFF_LOOP_DETECTED":
        progress = "Escalated to Senior Officer for department coordination review."
    elif full["status"] == "IN_PROGRESS":
        progress = "Department team is actively working on this task."
    else:
        progress = "Ready for department action."

    return {
        "task_id": full["task_id"],
        "grievance_id": full["grievance_id"],
        "title": full["title"],
        "description": full["description"],
        "department_id": full["department_id"],
        "department_name": full["department_name"],
        "assigned_officer": f"{full['department_name']} Team",
        "priority": full["priority"],
        "is_mandatory": full["is_mandatory"],
        "status": full["status"],
        "loop_status": full["loop_status"],
        "verification_status": full["verification_status"],
        "deadline": full["deadline"],
        "relative_deadline_hours": full["relative_deadline_hours"],
        "remaining_time_label": full["remaining_time_label"],
        "completed_at": full["completed_at"],
        "readiness_condition": full.get("readiness_condition"),
        "readiness_confirmed": bool(full.get("readiness_confirmed")),
        "needs_review": bool(full.get("needs_review")),
        "evidence_count": full.get("evidence_count", 0),
        "dependencies": [{"task_id": d["task_id"], "title": d["title"], "department_name": d["department_name"], "status": d["status"], "verification_status": d["verification_status"]} for d in full["dependencies"]],
        "blocked_by": [{"task_id": b["task_id"], "department_name": b["department_name"], "status": b["status"], "verification_status": b["verification_status"]} for b in full["blocked_by"]],
        "progress": progress,
    }


def seed_grv_2026_0006_demo(db: Session, reset_if_exists: bool = True) -> Dict[str, Any]:
    """
    Create or reset the canonical HackFusion Extension 03 demonstration grievance
    `GRV-2026-0006` with its 3 linked departmental tasks (Task A parallel w/ Task B; Task C blocked by A).
    """
    gid = "GRV-2026-0006"
    now = utcnow()
    existing_g = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == gid).first()
    cit = db.query(User).filter(User.role == "CITIZEN").order_by(User.id.asc()).first()

    if existing_g and not reset_if_exists:
        rows = db.query(DepartmentTask).filter(DepartmentTask.grievance_id == gid).order_by(DepartmentTask.task_id.asc()).all()
        return {"grievance_id": gid, "tasks": [serialize_task(db, r) for r in rows]}

    # Clean previous tasks for GRV-2026-0006 so demo reset is deterministic
    old_tasks = db.query(DepartmentTask).filter(DepartmentTask.grievance_id == gid).all()
    old_ids = [t.task_id for t in old_tasks]
    if old_ids:
        db.query(TaskDependency).filter(
            (TaskDependency.task_id.in_(old_ids)) | (TaskDependency.depends_on_task_id.in_(old_ids))
        ).delete(synchronize_session=False)
        db.query(TaskTransferHistory).filter(TaskTransferHistory.task_id.in_(old_ids)).delete(synchronize_session=False)
        db.query(TaskStatusHistory).filter(TaskStatusHistory.task_id.in_(old_ids)).delete(synchronize_session=False)
        db.query(TaskEscalation).filter(TaskEscalation.task_id.in_(old_ids)).delete(synchronize_session=False)
        db.query(DepartmentTask).filter(DepartmentTask.grievance_id == gid).delete(synchronize_session=False)
        db.commit()

    desc = (
        "A major water pipeline has burst near Parvenu Nagar, causing continuous water leakage and "
        "waterlogging. The flowing water has damaged the road surface and created potholes. "
        "A nearby streetlight has also stopped functioning."
    )
    if existing_g:
        existing_g.status = "IN_PROGRESS"
        existing_g.priority = "HIGH"
        existing_g.taluka = "Nanded"
        existing_g.locality = "Parvenu Nagar, Nanded, Maharashtra"
        existing_g.ai_summary = "Burst water pipeline causing road damage and streetlight malfunction."
        existing_g.raw_text = desc
        existing_g.masked_text = desc
        if cit and not existing_g.citizen_user_id:
            existing_g.citizen_user_id = cit.id
            existing_g.citizen_name = cit.name
        existing_g.updated_at = now
    else:
        db.add(
            GrievanceTicket(
                grievance_id=gid,
                citizen_user_id=cit.id if cit else None,
                citizen_name=cit.name if cit else "Citizen (Parvenu Nagar)",
                citizen_contact=cit.mobile_number if cit else None,
                language="English",
                raw_text=desc,
                masked_text=desc,
                ai_summary="Burst water pipeline causing road damage and streetlight malfunction.",
                category_id="C003",
                department_id="D002",
                department="Water Supply Department",
                assigned_officer="Water Operations Cell Duty Officer",
                taluka="Nanded",
                locality="Parvenu Nagar, Nanded, Maharashtra",
                priority="HIGH",
                status="IN_PROGRESS",
                sla_deadline=now + timedelta(hours=72),
                policy_gate_reason="Multi-department coordination required across Water, Electricity, and Road Maintenance.",
                suggested_sop="Coordinate burst pipeline repair in parallel with streetlight safety inspection, then restore road surface.",
                created_at=now,
                updated_at=now,
            )
        )
    db.flush()

    t_a = DepartmentTask(
        task_id="TASK-2026-0006-A",
        grievance_id=gid,
        data_scope="PRODUCTION",
        title="Water Operations Cell – Repair the burst pipeline",
        description="Stop water leakage and verify the pipeline repair at Parvenu Nagar.",
        department_id="D002",
        department_name="Water Operations Cell (Water Supply Department)",
        assigned_officer_name="Water Operations Officer",
        priority="HIGH",
        is_mandatory=True,
        status="READY",
        verification_status="UNVERIFIED",
        deadline=now + timedelta(hours=24),
        relative_deadline_hours=24,
        created_at=now,
        updated_at=now,
    )
    t_b = DepartmentTask(
        task_id="TASK-2026-0006-B",
        grievance_id=gid,
        data_scope="PRODUCTION",
        title="Electricity Department – Inspect and restore the damaged streetlight",
        description="Inspect electrical safety and repair the damaged streetlight in parallel with pipeline work.",
        department_id="D005",
        department_name="Electricity Distribution Department",
        assigned_officer_name="Electricity Duty Officer",
        priority="HIGH",
        is_mandatory=True,
        status="READY",
        verification_status="UNVERIFIED",
        deadline=now + timedelta(hours=24),
        relative_deadline_hours=24,
        created_at=now,
        updated_at=now,
    )
    t_c = DepartmentTask(
        task_id="TASK-2026-0006-C",
        grievance_id=gid,
        data_scope="PRODUCTION",
        title="Road Maintenance Department – Repair the damaged road and potholes",
        description="Restore the damaged road surface and potholes once Water Operations pipeline repair is completed and verified.",
        department_id="D001",
        department_name="Road Maintenance Department (PWD)",
        assigned_officer_name="Road Maintenance Officer",
        priority="HIGH",
        is_mandatory=True,
        status="BLOCKED",
        verification_status="UNVERIFIED",
        deadline=None,
        relative_deadline_hours=48,
        created_at=now,
        updated_at=now,
    )
    db.add_all([t_a, t_b, t_c])
    db.flush()
    db.add(TaskDependency(task_id=t_c.task_id, depends_on_task_id=t_a.task_id, created_at=now))
    _record_status_change(db, t_a, None, "READY", None, "SYSTEM", "Task A (Water Operations Cell) created READY (24h deadline).")
    _record_status_change(db, t_b, None, "READY", None, "SYSTEM", "Task B (Electricity Department) created READY in parallel (24h deadline).")
    _record_status_change(db, t_c, None, "BLOCKED", None, "SYSTEM", "Task C (Road Maintenance) BLOCKED until TASK-2026-0006-A is completed and verified (48h deadline starts on unlock).")
    db.commit()

    return {
        "grievance_id": gid,
        "location": "Parvenu Nagar, Nanded, Maharashtra",
        "tasks": [serialize_task(db, t_a), serialize_task(db, t_b), serialize_task(db, t_c)],
    }


def setup_demo_ext03(db: Session, scope: str = "BOTH") -> Dict[str, Any]:
    """
    Reset and create clearly labelled synthetic DEMO A and DEMO B records inside
    `department_tasks` (never modifying real production `grievances`).
    """
    scopes = ["DEMO_A", "DEMO_B"] if scope == "BOTH" else [scope]
    now = utcnow()
    created_ids: List[str] = []

    for sc in scopes:
        # Clean previous synthetic rows for this demo scope so re-running demo is idempotent
        old_tasks = db.query(DepartmentTask).filter(DepartmentTask.data_scope == sc).all()
        old_ids = [t.task_id for t in old_tasks]
        if old_ids:
            db.query(TaskDependency).filter(
                (TaskDependency.task_id.in_(old_ids)) | (TaskDependency.depends_on_task_id.in_(old_ids))
            ).delete(synchronize_session=False)
            db.query(TaskTransferHistory).filter(TaskTransferHistory.task_id.in_(old_ids)).delete(synchronize_session=False)
            db.query(TaskStatusHistory).filter(TaskStatusHistory.task_id.in_(old_ids)).delete(synchronize_session=False)
            db.query(TaskEscalation).filter(TaskEscalation.task_id.in_(old_ids)).delete(synchronize_session=False)
            db.query(DepartmentTask).filter(DepartmentTask.data_scope == sc).delete(synchronize_session=False)
            db.commit()

        if sc == "DEMO_A":
            gid = "GRV-DEMO-EXT03-001"
            t_a = DepartmentTask(
                task_id="TASK-A",
                grievance_id=gid,
                data_scope="DEMO_A",
                title="Repair burst pipeline",
                description="Stop active burst water pipeline leakage causing road and streetlight damage.",
                department_id="D002",
                department_name="Water Supply Department",
                assigned_officer_name="Water Supply Duty Officer (Demo)",
                priority="CRITICAL",
                is_mandatory=True,
                status="IN_PROGRESS",
                deadline=now + timedelta(hours=24),
                created_at=now,
                updated_at=now,
            )
            t_b = DepartmentTask(
                task_id="TASK-B",
                grievance_id=gid,
                data_scope="DEMO_A",
                title="Inspect damaged streetlight",
                description="Parallel inspection of water-damaged streetlight pole and wiring.",
                department_id="D005",
                department_name="Electricity Distribution Department",
                assigned_officer_name="Electricity Duty Officer (Demo)",
                priority="HIGH",
                is_mandatory=True,
                status="READY",
                deadline=now + timedelta(hours=36),
                created_at=now,
                updated_at=now,
            )
            t_c = DepartmentTask(
                task_id="TASK-C",
                grievance_id=gid,
                data_scope="DEMO_A",
                title="Repair damaged road",
                description="Resurface washed-out road section AFTER Water Supply completes pipeline repair.",
                department_id="D001",
                department_name="Road Maintenance / Public Works Department",
                assigned_officer_name="PWD Duty Officer (Demo)",
                priority="HIGH",
                is_mandatory=True,
                status="BLOCKED",
                deadline=now + timedelta(hours=72),
                created_at=now,
                updated_at=now,
            )
            db.add_all([t_a, t_b, t_c])
            db.flush()
            db.add(TaskDependency(task_id="TASK-C", depends_on_task_id="TASK-A", created_at=now))
            _record_status_change(db, t_a, None, "IN_PROGRESS", None, "DEMO_SETUP", "Pipeline repair started.")
            _record_status_change(db, t_b, None, "READY", None, "DEMO_SETUP", "Independent parallel task ready immediately.")
            _record_status_change(db, t_c, None, "BLOCKED", None, "DEMO_SETUP", "Blocked until TASK-A (Water Supply) is COMPLETED.")
            db.commit()
            created_ids.extend(["TASK-A", "TASK-B", "TASK-C"])

        elif sc == "DEMO_B":
            gid = "GRV-DEMO-LOOP-001"
            t_loop = DepartmentTask(
                task_id="TASK-LOOP-001",
                grievance_id=gid,
                data_scope="DEMO_B",
                title="Drainage & seepage junction ownership dispute",
                description="Unchanged task bouncing between Water Supply and Road Maintenance without progress.",
                department_id="D002",
                department_name="Water Supply Department",
                assigned_officer_name="Water Supply Duty Officer (Demo)",
                priority="HIGH",
                is_mandatory=True,
                status="READY",
                deadline=now + timedelta(hours=48),
                created_at=now,
                updated_at=now,
            )
            db.add(t_loop)
            db.flush()
            _record_status_change(db, t_loop, None, "READY", None, "DEMO_SETUP", "Initial ownership: Water Supply Department (D002).")
            db.commit()

            # Execute D002 -> D001 (unchanged), then D001 -> D002 (unchanged -> triggers A->B->A loop!)
            transfer_task(
                db=db, task=t_loop, to_department_id="D001",
                reason="Belongs to road drainage team, not water supply.",
                actor_id=None, actor_name="Water Supply Officer (Demo)",
                to_officer_name="PWD Officer (Demo)",
                progress_notes="", meaningful_progress=False,
            )
            transfer_task(
                db=db, task=t_loop, to_department_id="D002",
                reason="Surface wet due to pipeline — returning to water supply.",
                actor_id=None, actor_name="PWD Officer (Demo)",
                to_officer_name="Water Supply Officer (Demo)",
                progress_notes="", meaningful_progress=False,
            )
            created_ids.append("TASK-LOOP-001")

        elif sc == "GRV_2026_0006":
            res_6 = seed_grv_2026_0006_demo(db, reset_if_exists=True)
            created_ids.extend([t["task_id"] for t in res_6["tasks"]])

    return {"scope": scope, "synthetic_demo": True, "created_task_ids": created_ids}


_MULTI_DEPT_SPECS = [
    {
        "group": "water",
        "default_dept": "D002",
        "aliases": {"D002", "D022"},
        "title": "Repair burst water pipeline / stop leakage",
        "description": "Isolate and repair water pipeline burst or active leakage before road resurfacing begins.",
        "priority": "CRITICAL",
        "hours": 24,
        "pattern": re.compile(
            r"\b(water|pipline|pipeline|pipe\s*line|pipe|burst|leak(?:age|ing|s)?|tap|supply)\b|पाणी|पाईप|गळती|पानी|पाइप",
            re.IGNORECASE,
        ),
    },
    {
        "group": "electricity",
        "default_dept": "D005",
        "aliases": {"D005"},
        "title": "Inspect & repair damaged streetlight / electrical hazard",
        "description": "Parallel safety inspection and repair of affected street lamp, pole, or exposed wiring.",
        "priority": "HIGH",
        "hours": 36,
        "pattern": re.compile(
            r"\b(street\s*lamps?|street\s*lights?|streetlamps?|streetlights?|lamps?|lights?|poles?|electri\w*|wires?|wiring|cables?|shock)\b|पथदिवे|वीज|बिजली|खांब|तार",
            re.IGNORECASE,
        ),
    },
    {
        "group": "drainage",
        "default_dept": "D003",
        "aliases": {"D003", "D023"},
        "title": "Clear blocked drainage / sanitation hazard",
        "description": "Clear affected drain, sewage overflow, or waste buildup caused by the incident.",
        "priority": "HIGH",
        "hours": 36,
        "pattern": re.compile(
            r"\b(drain\w*|sewag\w*|sewers?|garbag\w*|waste|trash|litter|dumping|sanit\w*)\b|नाली|गटार|कचरा",
            re.IGNORECASE,
        ),
    },
    {
        "group": "road",
        "default_dept": "D001",
        "aliases": {"D001", "D021"},
        "title": "Repair & resurface damaged road",
        "description": "Restore washed-out or damaged road surface after underground pipe/drainage repairs complete.",
        "priority": "HIGH",
        "hours": 72,
        "pattern": re.compile(
            r"\b(roads?|rodes?|pothol\w*|footpaths?|sidewalks?|pavements?|asphalt)\b|रस्ता|रस्ते|खड्डे|सड़क|सडक|गड्ढे",
            re.IGNORECASE,
        ),
    },
]


_READINESS_DRY_RE = re.compile(
    r"\b(once\s+dry|when\s+dry|after\s+(?:it\s+)?dri(?:es|ed|ying)|dry\s+and\s+safe|once\s+(?:the\s+)?(?:road|surface|area)\s+is\s+dry|after\s+drying)\b",
    re.IGNORECASE,
)


def extract_readiness_condition(text: str, has_road: bool = False) -> Optional[str]:
    if not text:
        return None
    if _READINESS_DRY_RE.search(text):
        return "Road is dry and safe" if has_road else "Site is dry and safe"
    return None


def validate_ai_task_plan(
    db: Session,
    raw_tasks: Optional[List[Dict[str, Any]]],
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Deterministically validate AI-returned task graphs (departments, refs, self-loops, cycles)."""
    if not raw_tasks or not isinstance(raw_tasks, list):
        return [], []
    errors: List[str] = []
    valid_depts = {
        (r.department_id or "").strip().upper()
        for r in db.query(DepartmentDirectory.department_id).all()
        if r.department_id
    }
    valid_depts |= {"D001", "D002", "D003", "D004", "D005", "D021", "D022", "D023", "D026"}

    name_to_id = {
        "water": "D002", "water supply": "D002", "water supply department": "D002", "water operations": "D002",
        "electricity": "D005", "electric": "D005", "electricity distribution department": "D005", "power": "D005",
        "road": "D001", "roads": "D001", "pwd": "D001", "public works": "D001", "public works department": "D001", "road maintenance": "D001",
        "drainage": "D003", "sanitation": "D003", "sanitation department": "D003",
        "health": "D004", "public health": "D004",
    }

    normalized: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_tasks, start=1):
        if not isinstance(item, dict):
            errors.append(f"Task #{idx} is not an object.")
            continue
        tid = str(item.get("task_id") or f"T{idx}").strip().upper()
        if tid in seen_ids:
            errors.append(f"Duplicate local task_id '{tid}'.")
            continue
        seen_ids.add(tid)

        raw_did = str(item.get("department_id") or "").strip().upper()
        raw_dname = str(item.get("department") or "").strip().lower()
        did = raw_did if raw_did in valid_depts else name_to_id.get(raw_dname, "")
        if not did or did not in valid_depts:
            errors.append(f"Task '{tid}' references invalid department '{raw_did or raw_dname}'.")
            continue

        deps_raw = item.get("depends_on") or []
        if not isinstance(deps_raw, list):
            errors.append(f"Task '{tid}' has non-list depends_on.")
            continue
        deps = [str(d).strip().upper() for d in deps_raw if str(d).strip()]
        if tid in deps:
            errors.append(f"Self-dependency detected on task '{tid}'.")
            continue

        pri = str(item.get("priority") or "HIGH").strip().upper()
        if pri not in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
            pri = "HIGH"

        hours_raw = item.get("deadline_hours")
        try:
            hours = max(1, min(720, int(hours_raw))) if hours_raw else (72 if did in ("D001", "D021") else 24)
        except (TypeError, ValueError):
            hours = 72 if did in ("D001", "D021") else 24

        rc = str(item.get("readiness_condition") or "").strip() or None
        normalized.append({
            "local_id": tid,
            "department_id": did,
            "title": mask_pii(str(item.get("title") or item.get("description") or f"Department task {did}").strip())[:255],
            "description": mask_pii(str(item.get("description") or item.get("title") or "").strip())[:2000],
            "priority": pri,
            "hours": hours,
            "depends_on": deps,
            "readiness_condition": rc,
        })

    if errors:
        return [], errors

    by_id = {n["local_id"]: n for n in normalized}
    for n in normalized:
        for dep in n["depends_on"]:
            if dep not in by_id:
                errors.append(f"Task '{n['local_id']}' depends on unknown task '{dep}'.")
    if errors:
        return [], errors

    # DFS 3-color cycle detection
    color: Dict[str, int] = {k: 0 for k in by_id}

    def _has_cycle(node_id: str) -> bool:
        color[node_id] = 1
        for dep in by_id[node_id]["depends_on"]:
            if color[dep] == 1:
                return True
            if color[dep] == 0 and _has_cycle(dep):
                return True
        color[node_id] = 2
        return False

    for nid in by_id:
        if color[nid] == 0 and _has_cycle(nid):
            errors.append(f"Circular dependency detected involving task '{nid}'.")
            return [], errors

    return normalized, []


def detect_multi_departments(text: str, primary_department_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Detect distinct civic departments mentioned in a complaint (typo-tolerant, multilingual).

    Strips 'street lamp' / 'street light' phrases so they never falsely match Road.
    Computes AND dependencies (`depends_on_groups`) and physical `readiness_condition`.
    Returns specs in execution order; returns [] if fewer than 2 distinct departments match.
    """
    cleaned = (text or "").lower()
    if not cleaned.strip():
        return []
    prim = (primary_department_id or "").strip().upper()
    matched: List[Dict[str, Any]] = []
    seen_groups: set[str] = set()

    for spec in _MULTI_DEPT_SPECS:
        target_text = cleaned
        if spec["group"] == "road":
            target_text = re.sub(r"street[\s\-]*(lamps?|lights?)", " ", target_text)
        if spec["pattern"].search(target_text) or (prim and prim in spec["aliases"]):
            if spec["group"] in seen_groups:
                continue
            seen_groups.add(spec["group"])
            dept_id = prim if (prim and prim in spec["aliases"]) else spec["default_dept"]
            matched.append({**spec, "department_id": dept_id, "depends_on_groups": [], "readiness_condition": None})

    if len(matched) < 2:
        return []

    has_road = "road" in seen_groups
    readiness = extract_readiness_condition(text, has_road=has_road)
    for m in matched:
        if m["group"] == "road":
            # Road resurfacing waits for ALL upstream utility/hazard tasks (strict AND logic).
            deps = [g for g in ("water", "electricity", "drainage") if g in seen_groups]
            m["depends_on_groups"] = deps
            if readiness:
                m["readiness_condition"] = readiness
    return matched


def auto_create_multi_dept_tasks(
    db: Session,
    ticket: GrievanceTicket,
    ai_tasks: Optional[List[Dict[str, Any]]] = None,
) -> List[DepartmentTask]:
    """Idempotently decompose a multi-department grievance into linked `DepartmentTask` rows.

    - Independent tasks (e.g., Water & Electricity) start READY in parallel, auto-assign immediately,
      and notify their respective Duty Officers right away.
    - Dependent tasks (e.g., Road) start BLOCKED with ALL prerequisite edges (`T1` AND `T2`) and
      any `readiness_condition`, WITHOUT pre-assigning an officer until unlocked.
    - If one department lacks an active Duty Officer, only THAT task goes to Global Supervisor;
      other parallel tasks continue normally.
    """
    existing = (
        db.query(DepartmentTask)
        .filter(DepartmentTask.grievance_id == ticket.grievance_id)
        .order_by(DepartmentTask.created_at.asc(), DepartmentTask.task_id.asc())
        .all()
    )
    if existing:
        return existing

    # Prefer deterministically-validated AI task plan when valid & multi-dept; else rule fallback.
    validated_ai, ai_errors = validate_ai_task_plan(db, ai_tasks)
    if ai_errors:
        logger.warning("Rejected invalid AI task plan for %s: %s", ticket.grievance_id, ai_errors)

    now = utcnow()
    created_tasks: List[DepartmentTask] = []
    local_to_task: Dict[str, DepartmentTask] = {}
    planned_edges: List[Tuple[DepartmentTask, str]] = []

    if len(validated_ai) >= 2:
        for idx, spec in enumerate(validated_ai, start=1):
            did, dname = resolve_department(db, spec["department_id"])
            tid = f"{ticket.grievance_id}-{spec['local_id']}"
            has_deps = bool(spec["depends_on"])
            task = DepartmentTask(
                task_id=tid,
                grievance_id=ticket.grievance_id,
                data_scope="PRODUCTION",
                title=spec["title"],
                description=spec["description"],
                department_id=did,
                department_name=dname,
                assigned_officer_id=None,
                assigned_officer_name="Pending prerequisites" if has_deps else "Pending assignment",
                priority=spec["priority"],
                is_mandatory=True,
                status="READY",
                deadline=(None if has_deps else (now + timedelta(hours=spec["hours"]))),
                relative_deadline_hours=spec["hours"],
                readiness_condition=spec.get("readiness_condition"),
                readiness_confirmed=False,
                created_at=now,
                updated_at=now,
            )
            db.add(task)
            local_to_task[spec["local_id"]] = task
            created_tasks.append(task)
            for dep_local in spec["depends_on"]:
                planned_edges.append((task, dep_local))
    else:
        combined_text = f"{ticket.raw_text or ''} {ticket.ai_summary or ''}"
        specs = detect_multi_departments(combined_text, ticket.department_id)
        if len(specs) < 2:
            return []
        group_to_local: Dict[str, str] = {}
        for idx, spec in enumerate(specs, start=1):
            local_id = f"T{idx}"
            group_to_local[spec["group"]] = local_id
            did, dname = resolve_department(db, spec["department_id"])
            tid = f"{ticket.grievance_id}-{local_id}"
            has_deps = bool(spec.get("depends_on_groups"))
            task = DepartmentTask(
                task_id=tid,
                grievance_id=ticket.grievance_id,
                data_scope="PRODUCTION",
                title=spec["title"],
                description=spec["description"],
                department_id=did,
                department_name=dname,
                assigned_officer_id=None,
                assigned_officer_name="Pending prerequisites" if has_deps else "Pending assignment",
                priority=spec["priority"],
                is_mandatory=True,
                status="READY",
                deadline=(None if has_deps else (now + timedelta(hours=spec["hours"]))),
                relative_deadline_hours=spec["hours"],
                readiness_condition=spec.get("readiness_condition"),
                readiness_confirmed=False,
                created_at=now,
                updated_at=now,
            )
            db.add(task)
            local_to_task[local_id] = task
            created_tasks.append(task)
        for spec in specs:
            child_task = local_to_task[group_to_local[spec["group"]]]
            for dep_grp in spec.get("depends_on_groups") or []:
                if dep_grp in group_to_local:
                    planned_edges.append((child_task, group_to_local[dep_grp]))

    db.flush()

    # Wire ALL AND dependency edges (runs DFS cycle guard inside add_dependency).
    for child_task, dep_local in planned_edges:
        prereq_task = local_to_task.get(dep_local)
        if prereq_task:
            add_dependency(db, child_task, prereq_task.task_id, None, "AI_SYSTEM")

    # Assign & notify ONLY actionable READY tasks immediately; keep BLOCKED tasks unassigned until unlocked!
    for t in created_tasks:
        if t.status == "READY":
            _record_status_change(
                db, t, None, "READY", None, "AI_SYSTEM",
                "Auto-created from multi-department grievance; ready to start in parallel.",
                event_type="TASK_CREATED",
            )
            _assign_and_notify_task_officer(
                db, t, ticket.taluka, now,
                f"Auto-assigned parallel task for {t.department_name}.",
                event_type="TASK_AUTO_ASSIGNED",
            )

    if ticket.status == "OPEN":
        ticket.status = "IN_PROGRESS"
        ticket.updated_at = now

    dept_summary = ", ".join(
        f"{t.task_id} ({t.department_id}: {t.status})" for t in created_tasks
    )
    log_ai_action(
        db=db,
        grievance_id=ticket.grievance_id,
        action_type="MULTI_DEPT_TASKS_CREATED",
        confidence=0.95,
        reasoning=f"Decomposed grievance into {len(created_tasks)} linked department tasks: {dept_summary}.",
        actor="AI_SYSTEM",
    )
    db.commit()
    for t in created_tasks:
        db.refresh(t)
    return created_tasks
