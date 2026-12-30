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
    "PENDING", "READY", "IN_PROGRESS", "BLOCKED", "ON_HOLD", "COMPLETED", "REJECTED", "ESCALATED"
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
) -> None:
    db.add(
        TaskStatusHistory(
            task_id=task.task_id,
            from_status=from_status,
            to_status=to_status,
            changed_by_id=actor_id,
            changed_by_name=actor_name or "SYSTEM",
            reason=mask_pii(reason or ""),
            created_at=utcnow(),
        )
    )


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
        if p and p.status not in TERMINAL_OR_DONE:
            blockers.append({
                "task_id": p.task_id,
                "title": p.title,
                "department_id": p.department_id,
                "department_name": p.department_name,
                "status": p.status,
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

    if prereq.status not in TERMINAL_OR_DONE and task.status in ("PENDING", "READY"):
        prev = task.status
        task.status = "BLOCKED"
        task.updated_at = utcnow()
        _record_status_change(
            db, task, prev, "BLOCKED", actor_id, actor_name,
            f"Blocked waiting for prerequisite {prereq.task_id} ({prereq.department_name}).",
        )
    return edge


def unlock_dependent_tasks(
    db: Session,
    completed_task_id: str,
    actor_id: Optional[int],
    actor_name: str,
) -> List[str]:
    """Check all child tasks depending on `completed_task_id`; mark READY if all prerequisites are COMPLETED."""
    child_edges = db.query(TaskDependency).filter(TaskDependency.depends_on_task_id == completed_task_id).all()
    unlocked: List[str] = []
    for edge in child_edges:
        child = db.query(DepartmentTask).filter(DepartmentTask.task_id == edge.task_id).first()
        if not child or child.status not in ("BLOCKED", "PENDING"):
            continue
        remaining = get_incomplete_prerequisites(db, child.task_id)
        if not remaining:
            prev = child.status
            child.status = "READY"
            child.updated_at = utcnow()
            _record_status_change(
                db, child, prev, "READY", actor_id, actor_name,
                f"All prerequisites completed (unlocked by {completed_task_id}).",
            )
            unlocked.append(child.task_id)
    return unlocked


def get_incomplete_mandatory_tasks(db: Session, grievance_id: str) -> List[DepartmentTask]:
    return (
        db.query(DepartmentTask)
        .filter(
            DepartmentTask.grievance_id == grievance_id,
            DepartmentTask.is_mandatory == True,  # noqa: E712
            DepartmentTask.status != "COMPLETED",
        )
        .all()
    )


def _find_senior_officer(db: Session) -> Tuple[Optional[int], str]:
    senior = (
        db.query(User)
        .filter(User.role == "SENIOR_OFFICER", User.is_active == True)  # noqa: E712
        .order_by(User.id.asc())
        .first()
    )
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

        senior_id, senior_name = _find_senior_officer(db)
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
                loop_msg = f"Hand-off loop detected on task {task.task_id} ({' -> '.join(depts_involved)})"
                parts = [p.strip() for p in (parent_ticket.conflict_reason or "").split(";") if p.strip()]
                if loop_msg.lower() not in {p.lower() for p in parts}:
                    parts.append(loop_msg)
                parent_ticket.conflict_reason = "; ".join(parts)
                parent_ticket.updated_at = now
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
    if dl is not None and task.status != "COMPLETED":
        dl_cmp = dl.replace(tzinfo=None)
        now_cmp = now.replace(tzinfo=None)
        overdue = dl_cmp < now_cmp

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
        "has_meaningful_progress": bool(task.has_meaningful_progress),
        "progress_notes": task.progress_notes or "",
        "transfer_blocked": bool(task.transfer_blocked),
        "loop_flagged": bool(task.loop_flagged),
        "escalation_owner_id": task.escalation_owner_id,
        "escalation_owner_name": task.escalation_owner_name,
        "deadline": format_iso(task.deadline),
        "overdue": overdue,
        "completed_at": format_iso(task.completed_at),
        "completion_remarks": task.completion_remarks or "",
        "dependencies": prereqs,
        "blocked_by": blockers,
        "transfer_count": len(transfers),
        "created_at": format_iso(task.created_at),
        "updated_at": format_iso(task.updated_at),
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


def detect_multi_departments(text: str, primary_department_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Detect distinct civic departments mentioned in a complaint (typo-tolerant, multilingual).

    Strips 'street lamp' / 'street light' phrases so they never falsely match Road.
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
            matched.append({**spec, "department_id": dept_id})

    return matched if len(matched) >= 2 else []


def auto_create_multi_dept_tasks(db: Session, ticket: GrievanceTicket) -> List[DepartmentTask]:
    """Idempotently decompose a multi-department grievance into linked `DepartmentTask` rows.

    - Water (D002/D022) and Electricity (D005) start READY in parallel.
    - Road (D001/D021) starts BLOCKED waiting for Water (or Drainage if no Water task exists).
    - Does nothing for single-department complaints or if tasks already exist for this grievance.
    """
    existing = (
        db.query(DepartmentTask)
        .filter(DepartmentTask.grievance_id == ticket.grievance_id)
        .order_by(DepartmentTask.created_at.asc())
        .all()
    )
    if existing:
        return existing

    combined_text = f"{ticket.raw_text or ''} {ticket.ai_summary or ''}"
    specs = detect_multi_departments(combined_text, ticket.department_id)
    if len(specs) < 2:
        return []

    now = utcnow()
    created_by_group: Dict[str, DepartmentTask] = {}
    created_tasks: List[DepartmentTask] = []

    for idx, spec in enumerate(specs, start=1):
        did, dname = resolve_department(db, spec["department_id"])
        tid = f"{ticket.grievance_id}-T{idx}"
        task = DepartmentTask(
            task_id=tid,
            grievance_id=ticket.grievance_id,
            data_scope="PRODUCTION",
            title=spec["title"],
            description=spec["description"],
            department_id=did,
            department_name=dname,
            assigned_officer_name=f"{dname} Duty Queue",
            priority=spec["priority"],
            is_mandatory=True,
            status="READY",
            deadline=now + timedelta(hours=spec["hours"]),
            created_at=now,
            updated_at=now,
        )
        db.add(task)
        created_by_group[spec["group"]] = task
        created_tasks.append(task)

    db.flush()

    # Wire dependency DAG: Road waits for Water (or Drainage when Water is absent).
    road_task = created_by_group.get("road")
    blocker_task = created_by_group.get("water") or created_by_group.get("drainage")
    if road_task and blocker_task:
        add_dependency(db, road_task, blocker_task.task_id, None, "AI_SYSTEM")

    for t in created_tasks:
        if t.status == "READY":
            _record_status_change(
                db, t, None, "READY", None, "AI_SYSTEM",
                "Auto-created from multi-department grievance; ready to start in parallel.",
            )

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
