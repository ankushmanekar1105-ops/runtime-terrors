"""
Automated tests for Extension 03: Department Dependencies, Verification Lifecycle,
Relative Deadlines & Hand-off Loops.

Covers every item in Section 7:
- Fresh DB schema init & existing DB non-destructive upgrade (5 new columns + indexes + row preservation)
- Default verification state (`UNVERIFIED`)
- Lifecycle: UNVERIFIED -> PENDING_VERIFICATION -> VERIFIED & PENDING_VERIFICATION -> REJECTED -> Resubmit
- Unauthorized verification rejection (403) + metadata spoofing rejection (422)
- Completed-but-unverified Task A does NOT unlock Task C or permit grievance closure
- Verified Task A unlocks Task C (BLOCKED -> READY) and sets 48h relative deadline
- Rejected Task A keeps Task C BLOCKED & preserves rejection reason
- Electricity parallel execution (`TASK-2026-0006-B`)
- Deadline preservation during transfers and progress updates
- Chronological audit & verification history persistence after restart
- Concurrent verification safety (exactly one 200, second 409)
- A -> B -> A loop detection (`HANDOFF_LOOP_DETECTED`), transfer lock & Senior Officer intervention
"""
from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

os.environ["DATABASE_URL"] = f"sqlite:///{(BACKEND_DIR / 'tests' / '_test_ext03.db').as_posix()}"

from app.database import (  # noqa: E402
    AuditLog,
    Base,
    DepartmentTask,
    GrievanceTicket,
    InAppNotification,
    SessionLocal,
    TaskStatusHistory,
    User,
    _ensure_task_columns,
    engine,
    init_db_and_load_csvs,
)
from app.main import app  # noqa: E402
from app.security import create_access_token, generate_salt, hash_secret  # noqa: E402


@pytest.fixture()
def ext03_env():
    Base.metadata.drop_all(bind=engine)
    init_db_and_load_csvs()
    db = SessionLocal()

    specs = [
        ("CITIZEN", "9444444444", None, "Citizen T", None, None),
        ("DUTY_OFFICER", None, "water.ext03@nanded.gov.in", "Water Duty Officer", "D002", "Nanded"),
        ("SUPERVISOR", None, "watersup.ext03@nanded.gov.in", "Water Supervisor", "D002", "Nanded"),
        ("DUTY_OFFICER", None, "pwd.ext03@nanded.gov.in", "PWD Duty Officer", "D001", "Nanded"),
        ("SUPERVISOR", None, "pwdsup.ext03@nanded.gov.in", "PWD Supervisor", "D001", "Nanded"),
        ("DUTY_OFFICER", None, "elec.ext03@nanded.gov.in", "Electricity Duty Officer", "D005", "Nanded"),
        ("SUPERVISOR", None, "elecsup.ext03@nanded.gov.in", "Electricity Supervisor", "D005", "Nanded"),
        ("SENIOR_OFFICER", None, "senior.ext03@nanded.gov.in", "Senior Officer", None, "Nanded"),
    ]
    users = {}
    for role, mob, email, name, dept, taluka in specs:
        s = generate_salt()
        u = User(
            role=role,
            mobile_number=mob,
            email=email,
            name=name,
            district="Nanded",
            department_id=dept,
            taluka=taluka or "Nanded",
            is_active=True,
            is_verified=True,
            salt=s,
            password_hash=hash_secret("Pass1234!", s),
        )
        db.add(u)
        db.flush()
        users[name] = u
    db.commit()
    for u in users.values():
        db.refresh(u)

    cit = users["Citizen T"]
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

    def tok(u: User) -> str:
        ident = u.mobile_number or u.email or str(u.id)
        return create_access_token(u.id, u.role, ident, u.name, u.taluka, department_id=u.department_id)

    tokens = {
        "cit": tok(users["Citizen T"]),
        "duty": tok(users["Water Duty Officer"]),
        "sup_water": tok(users["Water Supervisor"]),
        "pwd": tok(users["PWD Duty Officer"]),
        "sup_pwd": tok(users["PWD Supervisor"]),
        "elec": tok(users["Electricity Duty Officer"]),
        "sup_elec": tok(users["Electricity Supervisor"]),
        "senior": tok(users["Senior Officer"]),
    }
    db.close()
    return TestClient(app), tokens


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_existing_database_migration_preserves_tasks_and_defaults(tmp_path):
    """Simulate a pre-upgrade SQLite DB missing the 5 new verification/deadline columns and verify safe upgrade."""
    import app.database as db_mod

    mig_db = tmp_path / "legacy_ext03.db"
    mig_engine = create_engine(f"sqlite:///{mig_db.as_posix()}", connect_args={"check_same_thread": False}, future=True)
    with mig_engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE department_tasks (
                task_id VARCHAR(64) PRIMARY KEY,
                grievance_id VARCHAR(64) NOT NULL,
                data_scope VARCHAR(24) NOT NULL DEFAULT 'PRODUCTION',
                title VARCHAR(255) NOT NULL,
                description TEXT DEFAULT '',
                department_id VARCHAR(64) NOT NULL,
                department_name VARCHAR(255) NOT NULL,
                assigned_officer_id INTEGER,
                assigned_officer_name VARCHAR(255),
                priority VARCHAR(20) NOT NULL DEFAULT 'MEDIUM',
                is_mandatory BOOLEAN NOT NULL DEFAULT 1,
                status VARCHAR(24) NOT NULL DEFAULT 'READY',
                has_meaningful_progress BOOLEAN NOT NULL DEFAULT 0,
                progress_notes TEXT DEFAULT '',
                transfer_blocked BOOLEAN NOT NULL DEFAULT 0,
                loop_flagged BOOLEAN NOT NULL DEFAULT 0,
                escalation_owner_id INTEGER,
                escalation_owner_name VARCHAR(255),
                deadline DATETIME,
                completed_at DATETIME,
                completion_remarks TEXT DEFAULT '',
                created_at DATETIME,
                updated_at DATETIME
            )
        """))
        conn.execute(text("""
            CREATE TABLE task_status_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id VARCHAR(64) NOT NULL,
                from_status VARCHAR(24),
                to_status VARCHAR(24) NOT NULL,
                changed_by_id INTEGER,
                changed_by_name VARCHAR(255) NOT NULL DEFAULT 'SYSTEM',
                reason TEXT DEFAULT '',
                created_at DATETIME
            )
        """))
        conn.execute(text("INSERT INTO department_tasks (task_id, grievance_id, title, department_id, department_name, status) VALUES ('OLD-OPEN', 'GRV-OLD-1', 'Open legacy', 'D002', 'Water', 'READY')"))
        conn.execute(text("INSERT INTO department_tasks (task_id, grievance_id, title, department_id, department_name, status) VALUES ('OLD-DONE', 'GRV-OLD-1', 'Done legacy', 'D001', 'PWD', 'COMPLETED')"))

    old_eng = db_mod.engine
    db_mod.engine = mig_engine
    try:
        _ensure_task_columns()
        with mig_engine.connect() as conn:
            cols = {r[1] for r in conn.execute(text("PRAGMA table_info(department_tasks)")).fetchall()}
            assert {"relative_deadline_hours", "verification_status", "verification_reason", "verified_by_id", "verified_by_name", "verified_at"}.issubset(cols)
            idxs = {r[1] for r in conn.execute(text("PRAGMA index_list(department_tasks)")).fetchall()}
            assert "ix_department_tasks_verification_status" in idxs
            rows = dict(conn.execute(text("SELECT task_id, verification_status FROM department_tasks")).fetchall())
            assert rows["OLD-OPEN"] == "UNVERIFIED"
            assert rows["OLD-DONE"] == "VERIFIED"
    finally:
        db_mod.engine = old_eng
        mig_engine.dispose()


def test_linked_tasks_dependencies_cycle_guard_and_closure_gate(ext03_env):
    client, tok = ext03_env
    gid = "GRV-PROD-E3-001"

    ra = client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={
        "task_id": "P-TASK-A", "title": "Repair burst pipeline", "department_id": "D002", "priority": "CRITICAL", "deadline_hours": 24,
    })
    assert ra.status_code == 201 and ra.json()["status"] == "READY"
    assert ra.json()["verification_status"] == "UNVERIFIED"

    # Spoofing verification_status via PATCH update rejected cleanly (422)
    assert client.patch("/api/officer/tasks/P-TASK-A", headers=_h(tok["duty"]), json={"verification_status": "VERIFIED"}).status_code == 422

    # Duplicate task creation blocked (409)
    assert client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={
        "title": "Repair burst pipeline", "department_id": "D002",
    }).status_code == 409

    rb = client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["elec"]), json={
        "task_id": "P-TASK-B", "title": "Inspect streetlight", "department_id": "D005", "priority": "HIGH", "deadline_hours": 24,
    })
    assert rb.status_code == 201 and rb.json()["status"] == "READY"

    rc = client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["pwd"]), json={
        "task_id": "P-TASK-C", "title": "Repair damaged road", "department_id": "D001", "priority": "HIGH",
        "depends_on_task_ids": ["P-TASK-A"], "relative_deadline_hours": 48,
    })
    assert rc.status_code == 201 and rc.json()["status"] == "BLOCKED"
    assert rc.json()["blocked_by"][0]["task_id"] == "P-TASK-A"

    # Ownership validation: Water officer (D002) CANNOT modify Road (D001) or Electricity (D005) tasks -> 403!
    assert client.patch("/api/officer/tasks/P-TASK-C", headers=_h(tok["duty"]), json={"status": "IN_PROGRESS"}).status_code == 403
    assert client.patch("/api/officer/tasks/P-TASK-B", headers=_h(tok["duty"]), json={"status": "COMPLETED"}).status_code == 403

    # Direct, indirect, and self circular dependencies rejected (400)
    r_cyc = client.post("/api/officer/tasks/P-TASK-A/dependencies", headers=_h(tok["duty"]), json={"depends_on_task_id": "P-TASK-C"})
    assert r_cyc.status_code == 400 and "circular" in r_cyc.json()["detail"].lower()

    client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={"task_id": "IC-A", "title": "Task IA", "department_id": "D002"})
    client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["pwd"]), json={"task_id": "IC-B", "title": "Task IB", "department_id": "D001", "depends_on_task_ids": ["IC-A"]})
    client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["elec"]), json={"task_id": "IC-C", "title": "Task IC", "department_id": "D005", "depends_on_task_ids": ["IC-B"]})
    assert client.post("/api/officer/tasks/IC-A/dependencies", headers=_h(tok["duty"]), json={"depends_on_task_id": "IC-C"}).status_code == 400
    assert client.post("/api/officer/tasks/IC-A/dependencies", headers=_h(tok["duty"]), json={"depends_on_task_id": "IC-A"}).status_code == 400
    assert client.post("/api/officer/tasks/IC-A/verify", headers=_h(tok["senior"]), json={"verified": True}).status_code == 200
    assert client.post("/api/officer/tasks/IC-B/verify", headers=_h(tok["senior"]), json={"verified": True}).status_code == 200
    assert client.post("/api/officer/tasks/IC-C/verify", headers=_h(tok["senior"]), json={"verified": True}).status_code == 200

    # CRITICAL: Duty officer marking P-TASK-A status=COMPLETED directly does NOT self-verify and does NOT unlock P-TASK-C!
    r_unver = client.patch("/api/officer/tasks/P-TASK-A", headers=_h(tok["duty"]), json={"status": "COMPLETED", "completion_remarks": "Claimed fixed"})
    assert r_unver.status_code == 200
    assert r_unver.json()["verification_status"] == "PENDING_VERIFICATION"
    assert r_unver.json()["unlocked_tasks"] == []
    assert client.get("/api/officer/tasks/P-TASK-C", headers=_h(tok["pwd"])).json()["status"] == "BLOCKED"
    assert client.patch("/api/officer/tasks/P-TASK-C", headers=_h(tok["pwd"]), json={"status": "IN_PROGRESS"}).status_code == 409

    # Grievance cannot be resolved while P-TASK-A is only COMPLETED (unverified) or P-TASK-B/C unfinished (409)
    assert client.patch(f"/api/officer/tickets/{gid}", headers=_h(tok["senior"]), json={"status": "RESOLVED", "resolution_notes": "Early"}).status_code == 409

    # Verify P-TASK-A -> P-TASK-C unlocks automatically to READY and recalculates 48h deadline!
    r_done_a = client.post("/api/officer/tasks/P-TASK-A/verify", headers=_h(tok["sup_water"]), json={"verified": True, "verification_notes": "Leakage stopped."})
    assert r_done_a.status_code == 200
    assert r_done_a.json()["verification_status"] == "VERIFIED"
    assert "P-TASK-C" in r_done_a.json()["unlocked_tasks"]
    assert r_done_a.json()["grievance_eligible_for_closure"] is False
    c_after = client.get("/api/officer/tasks/P-TASK-C", headers=_h(tok["pwd"])).json()
    assert c_after["status"] == "READY" and c_after["deadline"] is not None

    # Complete & verify P-TASK-B and P-TASK-C -> Grievance eligible for closure!
    assert client.post("/api/officer/tasks/P-TASK-B/verify", headers=_h(tok["sup_elec"]), json={"verified": True}).status_code == 200
    assert client.post("/api/officer/tasks/P-TASK-C/verify", headers=_h(tok["sup_pwd"]), json={"verified": True}).status_code == 200
    assert client.get(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["senior"])).json()["eligible_for_closure"] is True

    # Completed & verified task cannot be reopened, reassigned, or re-verified (409)
    assert client.patch("/api/officer/tasks/P-TASK-A", headers=_h(tok["duty"]), json={"status": "READY"}).status_code == 409
    assert client.post("/api/officer/tasks/P-TASK-A/assign", headers=_h(tok["duty"]), json={"assigned_officer_name": "Someone"}).status_code == 409
    assert client.post("/api/officer/tasks/P-TASK-A/verify", headers=_h(tok["senior"]), json={"verified": True}).status_code == 409

    r_res = client.patch(f"/api/officer/tickets/{gid}", headers=_h(tok["senior"]), json={"status": "RESOLVED", "resolution_notes": "All departments verified."})
    assert r_res.status_code == 200 and r_res.json()["status"] == "RESOLVED"


def test_canonical_grv_2026_0006_verification_rejection_concurrency_and_restart(ext03_env):
    client, tok = ext03_env
    gid = "GRV-2026-0006"

    # Step 1-4: Load GRV-2026-0006 (Water READY 24h, Electricity READY 24h parallel, Road BLOCKED 48h relative)
    r_seed = client.post("/api/officer/tasks/demo-0006", headers=_h(tok["duty"]))
    assert r_seed.status_code == 200 and r_seed.json()["grievance_id"] == gid
    t_list = client.get(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"])).json()
    by_id = {t["task_id"]: t for t in t_list["tasks"]}
    assert by_id["TASK-2026-0006-A"]["status"] == "READY" and by_id["TASK-2026-0006-A"]["verification_status"] == "UNVERIFIED"
    assert by_id["TASK-2026-0006-B"]["status"] == "READY" and by_id["TASK-2026-0006-B"]["relative_deadline_hours"] == 24
    assert by_id["TASK-2026-0006-C"]["status"] == "BLOCKED" and by_id["TASK-2026-0006-C"]["relative_deadline_hours"] == 48
    assert by_id["TASK-2026-0006-C"]["deadline"] is None  # Starts only upon Task A verification!

    # Unrelated citizen denied (403); owning citizen & linked department officers inspect GRV-2026-0006
    assert client.get(f"/api/grievances/{gid}", headers=_h(tok["cit"])).status_code == 403
    db = SessionLocal()
    owner_u = db.query(User).filter(User.role == "CITIZEN").order_by(User.id.asc()).first()
    tok_owner = create_access_token(owner_u.id, owner_u.role, owner_u.mobile_number or owner_u.email, owner_u.name, owner_u.taluka)
    db.close()
    det_cit = client.get(f"/api/grievances/{gid}", headers=_h(tok_owner)).json()
    assert len(det_cit["department_tasks"]) == 3
    assert client.get(f"/api/grievances/{gid}", headers=_h(tok["pwd"])).status_code == 200
    assert client.get(f"/api/grievances/{gid}", headers=_h(tok["elec"])).status_code == 200

    # Electricity (Task B) proceeds independently while Road (Task C) stays BLOCKED
    assert client.patch("/api/officer/tasks/TASK-2026-0006-B", headers=_h(tok["elec"]), json={"status": "IN_PROGRESS"}).status_code == 200
    assert client.patch("/api/officer/tasks/TASK-2026-0006-C", headers=_h(tok["pwd"]), json={"status": "IN_PROGRESS"}).status_code == 409

    # Water starts & submits for verification -> UNVERIFIED -> PENDING_VERIFICATION
    assert client.patch("/api/officer/tasks/TASK-2026-0006-A", headers=_h(tok["duty"]), json={"status": "IN_PROGRESS"}).status_code == 200
    r_pend = client.patch("/api/officer/tasks/TASK-2026-0006-A", headers=_h(tok["duty"]), json={
        "status": "PENDING_VERIFICATION", "completion_remarks": "Pipeline clamped; awaiting verification.",
    })
    assert r_pend.status_code == 200 and r_pend.json()["verification_status"] == "PENDING_VERIFICATION"
    assert client.get("/api/officer/tasks/TASK-2026-0006-C", headers=_h(tok["pwd"])).json()["status"] == "BLOCKED"

    # Unauthorized verifications blocked (403 for Duty Officer, Citizen, and cross-dept Supervisor)
    assert client.post("/api/officer/tasks/TASK-2026-0006-A/verify", headers=_h(tok["duty"]), json={"verified": True}).status_code == 403
    assert client.post("/api/officer/tasks/TASK-2026-0006-A/verify", headers=_h(tok["cit"]), json={"verified": True}).status_code == 403
    assert client.post("/api/officer/tasks/TASK-2026-0006-A/verify", headers=_h(tok["sup_pwd"]), json={"verified": True}).status_code == 403

    # Rejection requires non-empty reason (422); valid rejection -> REJECTED & keeps Task C BLOCKED!
    assert client.post("/api/officer/tasks/TASK-2026-0006-A/verify", headers=_h(tok["sup_water"]), json={"verified": False, "verification_notes": "  "}).status_code == 422
    r_rej = client.post("/api/officer/tasks/TASK-2026-0006-A/verify", headers=_h(tok["sup_water"]), json={
        "verified": False, "verification_notes": "Minor seepage still visible at north joint.",
    })
    assert r_rej.status_code == 200
    assert r_rej.json()["verification_status"] == "REJECTED"
    assert "seepage" in r_rej.json()["verification_reason"]
    assert r_rej.json()["status"] == "IN_PROGRESS"
    assert client.get("/api/officer/tasks/TASK-2026-0006-C", headers=_h(tok["pwd"])).json()["status"] == "BLOCKED"

    # Water corrects work and resubmits -> PENDING_VERIFICATION
    r_resub = client.patch("/api/officer/tasks/TASK-2026-0006-A", headers=_h(tok["duty"]), json={
        "status": "PENDING_VERIFICATION", "completion_remarks": "North joint re-sealed and pressure tested.",
    })
    assert r_resub.status_code == 200 and r_resub.json()["verification_status"] == "PENDING_VERIFICATION"

    # Concurrent verification requests: exactly one succeeds (200) and the second gets 409!
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(client.post, "/api/officer/tasks/TASK-2026-0006-A/verify", headers=_h(tok["sup_water"]), json={"verified": True, "verification_notes": "Confirmed dry."})
        f2 = pool.submit(client.post, "/api/officer/tasks/TASK-2026-0006-A/verify", headers=_h(tok["senior"]), json={"verified": True, "verification_notes": "Confirmed dry."})
        statuses = sorted([f1.result().status_code, f2.result().status_code])
    assert statuses == [200, 409]

    # Task C automatically unlocked READY with 48h relative deadline from Task A verification!
    c_unlocked = client.get("/api/officer/tasks/TASK-2026-0006-C", headers=_h(tok["pwd"])).json()
    a_verified = client.get("/api/officer/tasks/TASK-2026-0006-A", headers=_h(tok["duty"])).json()
    assert c_unlocked["status"] == "READY"
    assert a_verified["verification_status"] == "VERIFIED" and a_verified["verified_by_name"] is not None
    dt_ver = datetime.fromisoformat(a_verified["verified_at"].replace("Z", "+00:00"))
    dt_c_dl = datetime.fromisoformat(c_unlocked["deadline"].replace("Z", "+00:00"))
    assert abs((dt_c_dl - dt_ver).total_seconds() - 48 * 3600) <= 5

    # Verify audit history includes TASK_UNLOCKED and DEADLINE_RECALCULATED & persists across restart
    init_db_and_load_csvs()
    hist = client.get("/api/officer/tasks/TASK-2026-0006-C/history", headers=_h(tok["senior"])).json()
    ev_types = {h["event_type"] for h in hist["status_history"]}
    assert {"TASK_UNLOCKED", "DEADLINE_RECALCULATED"}.issubset(ev_types)

    db = SessionLocal()
    assert db.query(DepartmentTask).filter(DepartmentTask.task_id == "TASK-2026-0006-A").first().verification_status == "VERIFIED"
    assert db.query(TaskStatusHistory).filter(TaskStatusHistory.task_id == "TASK-2026-0006-A", TaskStatusHistory.event_type == "VERIFICATION_REJECTED").count() == 1
    db.close()

    # Step 11-12: Finish & verify Electricity + Road -> parent grievance now resolves!
    assert client.post("/api/officer/tasks/TASK-2026-0006-B/verify", headers=_h(tok["sup_elec"]), json={"verified": True}).status_code == 200
    assert client.patch(f"/api/officer/tickets/{gid}", headers=_h(tok["senior"]), json={"status": "RESOLVED"}).status_code == 409
    assert client.post("/api/officer/tasks/TASK-2026-0006-C/verify", headers=_h(tok["sup_pwd"]), json={"verified": True}).status_code == 200
    assert client.patch(f"/api/officer/tickets/{gid}", headers=_h(tok["senior"]), json={"status": "RESOLVED", "resolution_notes": "All 3 tasks verified complete."}).status_code == 200


def test_legitimate_progress_transfer_deadline_preservation_and_handoff_loop(ext03_env):
    client, tok = ext03_env
    gid = "GRV-PROD-E3-001"

    # Deadline preservation during transfer & progress notes updates
    r_leg = client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={
        "task_id": "LEGIT-1", "title": "Inspect junction", "department_id": "D002", "deadline_hours": 36,
    })
    orig_deadline = r_leg.json()["deadline"]
    client.patch("/api/officer/tasks/LEGIT-1", headers=_h(tok["duty"]), json={"progress_notes": "Valve checked"})
    assert client.get("/api/officer/tasks/LEGIT-1", headers=_h(tok["duty"])).json()["deadline"] == orig_deadline

    assert client.post("/api/officer/tasks/LEGIT-1/transfer", headers=_h(tok["duty"]), json={
        "to_department_id": "D001", "reason": "Pipe capped; road resurfacing next",
        "progress_notes": "Shutoff valve replaced and tested.", "meaningful_progress": True,
    }).json()["loop_detected"] is False
    assert client.get("/api/officer/tasks/LEGIT-1", headers=_h(tok["pwd"])).json()["deadline"] == orig_deadline
    assert client.post("/api/officer/tasks/LEGIT-1/transfer", headers=_h(tok["pwd"]), json={
        "to_department_id": "D002", "reason": "Final pressure check after road patch",
        "progress_notes": "Road sub-base compacted.", "meaningful_progress": True,
    }).json()["loop_detected"] is False

    # Linear transfer A -> B -> C without repeating -> NO loop
    client.post(f"/api/officer/grievances/{gid}/tasks", headers=_h(tok["duty"]), json={
        "task_id": "LIN-1", "title": "Linear inspection", "department_id": "D002",
    })
    assert client.post("/api/officer/tasks/LIN-1/transfer", headers=_h(tok["duty"]), json={"to_department_id": "D001", "reason": "Check sub-base"}).json()["loop_detected"] is False
    assert client.post("/api/officer/tasks/LIN-1/transfer", headers=_h(tok["pwd"]), json={"to_department_id": "D005", "reason": "Check pole"}).json()["loop_detected"] is False

    # Run Demo A & Demo B (isolated from GRV-DEMO-% production grievances)
    r_demo = client.post("/api/officer/tasks/demo", headers=_h(tok["duty"]), json={"scope": "BOTH"})
    assert r_demo.status_code == 200 and set(r_demo.json()["created_task_ids"]) == {"TASK-A", "TASK-B", "TASK-C", "TASK-LOOP-001"}

    db = SessionLocal()
    assert db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id.like("GRV-DEMO-%")).count() == 0
    db.close()

    loop_task = client.get("/api/officer/tasks/TASK-LOOP-001", headers=_h(tok["senior"])).json()
    assert loop_task["status"] == "ESCALATED" and loop_task["loop_status"] == "HANDOFF_LOOP_DETECTED"
    assert loop_task["transfer_blocked"] is True and loop_task["escalation_owner_name"] == "Senior Officer"

    # Further automatic transfers, status changes, and reassignments are ALL blocked (409)
    assert client.post("/api/officer/tasks/TASK-LOOP-001/transfer", headers=_h(tok["duty"]), json={"to_department_id": "D001", "reason": "Bounce"}).status_code == 409
    assert client.patch("/api/officer/tasks/TASK-LOOP-001", headers=_h(tok["duty"]), json={"status": "IN_PROGRESS"}).status_code == 409
    assert client.post("/api/officer/tasks/TASK-LOOP-001/assign", headers=_h(tok["duty"]), json={"assigned_officer_name": "Bypass"}).status_code == 409
    assert client.delete("/api/officer/tasks/TASK-LOOP-001/history").status_code in (404, 405)

    # RBAC + Senior Officer escalation resolution
    assert client.get("/api/officer/tasks", headers=_h(tok["cit"])).status_code == 403
    assert client.get("/api/officer/escalations", headers=_h(tok["duty"])).status_code == 403
    assert client.post("/api/officer/tasks/TASK-LOOP-001/resolve-loop", headers=_h(tok["duty"]), json={
        "assigned_department_id": "D001", "assigned_officer_name": "PWD Lead", "decision": "Nope", "override_reason": "Nope",
    }).status_code == 403

    r_res = client.post("/api/officer/tasks/TASK-LOOP-001/resolve-loop", headers=_h(tok["senior"]), json={
        "assigned_department_id": "D001", "assigned_officer_name": "Executive Engineer PWD",
        "decision": "Drainage culvert falls under PWD jurisdiction.",
        "override_reason": "Senior Officer jurisdiction ruling to end A->B->A loop.",
        "resume_status": "READY",
    })
    assert r_res.status_code == 200 and r_res.json()["transfer_blocked"] is False and r_res.json()["status"] == "READY"
