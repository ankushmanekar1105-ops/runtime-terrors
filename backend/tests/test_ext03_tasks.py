"""
Automated tests for Extension 03: Department Dependencies & Hand-off Loops.

Covers:
- Multiple linked tasks under one grievance (parallel + dependent)
- Blocked task enforcement (409) & automatic readiness after prerequisite completes
- Circular dependency prevention (400)
- Grievance closure gate (409 while mandatory tasks incomplete; 200 after all complete)
- Legitimate transfer with meaningful progress does NOT trigger loop
- Unchanged A -> B -> A loop detection, transfer lock, Senior Officer escalation & override
- RBAC (Citizen 403, Duty Officer 403 on resolve-loop, Senior Officer 200)
- Production / Demo data isolation
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

os.environ["DATABASE_URL"] = f"sqlite:///{(BACKEND_DIR / 'tests' / '_test_ext03.db').as_posix()}"

from app.database import AuditLog, Base, GrievanceTicket, InAppNotification, SessionLocal, User, engine, init_db_and_load_csvs  # noqa: E402
from app.main import app  # noqa: E402
from app.security import create_access_token, generate_salt, hash_secret  # noqa: E402


@pytest.fixture()
def ext03_env():
    Base.metadata.drop_all(bind=engine)
    init_db_and_load_csvs()
    db = SessionLocal()

    s1, s2, s3 = generate_salt(), generate_salt(), generate_salt()
    cit = User(role="CITIZEN", mobile_number="9444444444", name="Citizen T", taluka="Nanded", salt=s1, password_hash=hash_secret("1234", s1))
    duty = User(role="DUTY_OFFICER", email="duty.ext03@nanded.gov.in", name="Duty Officer", district="Nanded", department_id="D002", taluka="Nanded", salt=s2, password_hash=hash_secret("Pass1234!", s2))
    senior = User(role="SENIOR_OFFICER", email="senior.ext03@nanded.gov.in", name="Senior Officer", district="Nanded", taluka="Nanded", salt=s3, password_hash=hash_secret("Pass1234!", s3))
    db.add_all([cit, duty, senior])
    db.commit()
    for u in (cit, duty, senior):
        db.refresh(u)

    db.add(
        GrievanceTicket(
            grievance_id="GRV-PROD-E3-001",
            citizen_user_id=cit.id,
            citizen_name=cit.name,
            raw_text="Burst water pipeline damaged road and streetlight.",
            masked_text="Burst water pipeline damaged road and streetlight.",
            ai_summary="Burst pipeline + road + streetlight.",
            category_id="C003",
            department_id="D002",
            department="Water Supply Department",
            taluka="Nanded",
            locality="Ward 4",
            priority="CRITICAL",
            status="OPEN",
        )
    )
    db.commit()

    tokens = {
        "cit": create_access_token(cit.id, "CITIZEN", cit.mobile_number, cit.name, cit.taluka),
        "duty": create_access_token(duty.id, "DUTY_OFFICER", duty.email, duty.name, duty.taluka),
        "senior": create_access_token(senior.id, "SENIOR_OFFICER", senior.email, senior.name, senior.taluka),
    }
    db.close()
    return TestClient(app), tokens


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_linked_tasks_dependencies_cycle_guard_and_closure_gate(ext03_env):
    client, tok = ext03_env
    gid = "GRV-PROD-E3-001"

    # Create TASK-A (Water Supply, ready), TASK-B (Electricity, parallel ready), TASK-C (Road, depends on TASK-A -> BLOCKED)
    ra = client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={
        "task_id": "P-TASK-A", "title": "Repair burst pipeline", "department_id": "D002", "priority": "CRITICAL",
    })
    assert ra.status_code == 201 and ra.json()["status"] == "READY"

    rb = client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={
        "task_id": "P-TASK-B", "title": "Inspect streetlight", "department_id": "D005", "priority": "HIGH",
    })
    assert rb.status_code == 201 and rb.json()["status"] == "READY"

    rc = client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={
        "task_id": "P-TASK-C", "title": "Repair damaged road", "department_id": "D001", "priority": "HIGH", "depends_on_task_ids": ["P-TASK-A"],
    })
    assert rc.status_code == 201 and rc.json()["status"] == "BLOCKED"
    assert rc.json()["blocked_by"][0]["task_id"] == "P-TASK-A"

    # Direct circular dependency P-TASK-A -> P-TASK-C must be rejected (400)
    r_cyc = client.post("/api/officer/tasks/P-TASK-A/dependencies", headers=_h(tok["duty"]), json={"depends_on_task_id": "P-TASK-C"})
    assert r_cyc.status_code == 400 and "circular" in r_cyc.json()["detail"].lower()

    # Indirect circular dependency (IC-B -> IC-A, IC-C -> IC-B, IC-A -> IC-C) & self-dependency must be rejected (400)
    client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={"task_id": "IC-A", "title": "Task IA", "department_id": "D002"})
    client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={"task_id": "IC-B", "title": "Task IB", "department_id": "D001", "depends_on_task_ids": ["IC-A"]})
    client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={"task_id": "IC-C", "title": "Task IC", "department_id": "D005", "depends_on_task_ids": ["IC-B"]})
    assert client.post("/api/officer/tasks/IC-A/dependencies", headers=_h(tok["duty"]), json={"depends_on_task_id": "IC-C"}).status_code == 400
    assert client.post("/api/officer/tasks/IC-A/dependencies", headers=_h(tok["duty"]), json={"depends_on_task_id": "IC-A"}).status_code == 400
    for tid in ("IC-A", "IC-B", "IC-C"):
        assert client.patch(f"/api/officer/tasks/{tid}", headers=_h(tok["duty"]), json={"status": "COMPLETED"}).status_code == 200

    # Starting or completing blocked TASK-C must be rejected (409)
    assert client.patch("/api/officer/tasks/P-TASK-C", headers=_h(tok["duty"]), json={"status": "IN_PROGRESS"}).status_code == 409

    # Grievance cannot be resolved while mandatory tasks are incomplete (409)
    assert client.patch(f"/api/officer/tickets/{gid}", headers=_h(tok["senior"]), json={"status": "RESOLVED", "resolution_notes": "Trying early"}).status_code == 409

    # Complete TASK-A -> TASK-C automatically unlocks to READY!
    r_done_a = client.patch("/api/officer/tasks/P-TASK-A", headers=_h(tok["duty"]), json={"status": "COMPLETED", "completion_remarks": "Pipeline repaired."})
    assert r_done_a.status_code == 200
    assert "P-TASK-C" in r_done_a.json()["unlocked_tasks"]
    assert r_done_a.json()["grievance_eligible_for_closure"] is False
    assert client.get("/api/officer/tasks/P-TASK-C", headers=_h(tok["duty"])).json()["status"] == "READY"

    # Complete TASK-B & TASK-C -> Grievance now eligible for closure!
    assert client.patch("/api/officer/tasks/P-TASK-B", headers=_h(tok["duty"]), json={"status": "COMPLETED"}).status_code == 200
    r_done_c = client.patch("/api/officer/tasks/P-TASK-C", headers=_h(tok["duty"]), json={"status": "COMPLETED"})
    assert r_done_c.status_code == 200 and r_done_c.json()["grievance_eligible_for_closure"] is True

    # Completed task cannot be reopened or reassigned directly (409)
    assert client.patch("/api/officer/tasks/P-TASK-A", headers=_h(tok["duty"]), json={"status": "READY"}).status_code == 409
    assert client.post("/api/officer/tasks/P-TASK-A/assign", headers=_h(tok["duty"]), json={"assigned_officer_name": "Someone"}).status_code == 409

    r_res = client.patch(f"/api/officer/tickets/{gid}", headers=_h(tok["senior"]), json={"status": "RESOLVED", "resolution_notes": "All departments completed."})
    assert r_res.status_code == 200 and r_res.json()["status"] == "RESOLVED"


def test_legitimate_progress_transfer_vs_handoff_loop_and_rbac(ext03_env):
    client, tok = ext03_env
    gid = "GRV-PROD-E3-001"

    # Create task for legitimate transfer with meaningful progress -> NO loop
    client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={
        "task_id": "LEGIT-1", "title": "Inspect junction", "department_id": "D002",
    })
    assert client.post("/api/officer/tasks/LEGIT-1/transfer", headers=_h(tok["duty"]), json={
        "to_department_id": "D001", "reason": "Pipe capped; road resurfacing next",
        "progress_notes": "Shutoff valve replaced and tested.", "meaningful_progress": True,
    }).json()["loop_detected"] is False
    assert client.post("/api/officer/tasks/LEGIT-1/transfer", headers=_h(tok["duty"]), json={
        "to_department_id": "D002", "reason": "Final pressure check after road patch",
        "progress_notes": "Road sub-base compacted.", "meaningful_progress": True,
    }).json()["loop_detected"] is False

    # Transfer across distinct departments A -> B -> C without repeating ownership -> NO loop
    client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={
        "task_id": "LIN-1", "title": "Linear inspection", "department_id": "D002",
    })
    assert client.post("/api/officer/tasks/LIN-1/transfer", headers=_h(tok["duty"]), json={
        "to_department_id": "D001", "reason": "Check road sub-base",
    }).json()["loop_detected"] is False
    assert client.post("/api/officer/tasks/LIN-1/transfer", headers=_h(tok["duty"]), json={
        "to_department_id": "D005", "reason": "Check nearby pole",
    }).json()["loop_detected"] is False

    # Reassignment on a normal unlocked task succeeds and logs audit
    r_asn = client.post("/api/officer/tasks/LIN-1/assign", headers=_h(tok["duty"]), json={
        "department_id": "D005", "assigned_officer_name": "Elec Lead", "reason": "Field handoff",
    })
    assert r_asn.status_code == 200 and r_asn.json()["assigned_officer_name"] == "Elec Lead"

    # Run Demo A & Demo B (isolated from production grievances)
    r_demo = client.post("/api/officer/tasks/demo", headers=_h(tok["duty"]), json={"scope": "BOTH"})
    assert r_demo.status_code == 200
    assert set(r_demo.json()["created_task_ids"]) == {"TASK-A", "TASK-B", "TASK-C", "TASK-LOOP-001"}

    # Confirm zero demo grievances added to production `grievances`
    db = SessionLocal()
    assert db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id.like("GRV-DEMO-%")).count() == 0
    db.close()

    # Demo B task must be ESCALATED, transfer_blocked, owned by Senior Officer!
    loop_task = client.get("/api/officer/tasks/TASK-LOOP-001", headers=_h(tok["senior"])).json()
    assert loop_task["status"] == "ESCALATED"
    assert loop_task["loop_flagged"] is True
    assert loop_task["transfer_blocked"] is True
    assert loop_task["escalation_owner_name"] == "Senior Officer"

    # Further automatic transfers, status changes, and reassignments are ALL blocked (409)
    assert client.post("/api/officer/tasks/TASK-LOOP-001/transfer", headers=_h(tok["duty"]), json={
        "to_department_id": "D001", "reason": "Sending back again",
    }).status_code == 409
    assert client.patch("/api/officer/tasks/TASK-LOOP-001", headers=_h(tok["duty"]), json={
        "status": "IN_PROGRESS", "reason": "Trying to bypass loop lock",
    }).status_code == 409
    assert client.post("/api/officer/tasks/TASK-LOOP-001/assign", headers=_h(tok["duty"]), json={
        "department_id": "D005", "assigned_officer_name": "Bypass Officer", "reason": "Trying to bypass loop lock",
    }).status_code == 409

    # Transfer history is immutable (DELETE / PATCH rejected)
    assert client.delete("/api/officer/tasks/TASK-LOOP-001/history").status_code in (404, 405)
    assert client.patch("/api/officer/tasks/TASK-LOOP-001/history", headers=_h(tok["senior"]), json={}).status_code in (404, 405)

    # Senior Officer received an escalation notification + production AuditLog entries recorded
    db = SessionLocal()
    assert db.query(InAppNotification).filter(InAppNotification.notif_type == "ESCALATION").count() >= 1
    audit_types = {a.action_type for a in db.query(AuditLog).filter(AuditLog.grievance_id == gid).all()}
    assert {"TASK_CREATED", "TASK_TRANSFERRED", "TASK_REASSIGNED"}.issubset(audit_types)
    db.close()

    # RBAC: Citizen cannot view tasks; Duty Officer cannot resolve loop or view escalations queue
    assert client.get("/api/officer/tasks", headers=_h(tok["cit"])).status_code == 403
    assert client.get("/api/officer/escalations", headers=_h(tok["duty"])).status_code == 403
    assert client.post("/api/officer/tasks/TASK-LOOP-001/resolve-loop", headers=_h(tok["duty"]), json={
        "assigned_department_id": "D001", "assigned_officer_name": "PWD Lead",
        "decision": "Try unauthorized override", "override_reason": "Nope",
    }).status_code == 403

    # Senior Officer views escalation queue & resolves loop cleanly!
    escs = client.get("/api/officer/escalations?status=OPEN", headers=_h(tok["senior"])).json()
    assert escs["total"] == 1
    assert len(escs["escalations"][0]["transfer_history"]) == 2

    r_res = client.post("/api/officer/tasks/TASK-LOOP-001/resolve-loop", headers=_h(tok["senior"]), json={
        "assigned_department_id": "D001", "assigned_officer_name": "Executive Engineer PWD",
        "decision": "Drainage culvert falls under PWD jurisdiction.",
        "override_reason": "Senior Officer jurisdiction ruling to end A->B->A loop.",
        "resume_status": "READY",
    })
    assert r_res.status_code == 200
    assert r_res.json()["transfer_blocked"] is False
    assert r_res.json()["loop_flagged"] is False
    assert r_res.json()["status"] == "READY"
    assert r_res.json()["assigned_officer_name"] == "Executive Engineer PWD"
