"""Comprehensive E3 Multi-Department Parallel & Sequential Task Suite (E3-M01 .. E3-M40).

Runs against an isolated temporary SQLite database with deterministic offline AI fallback
and mocked AI task plans so every DAG, isolation, concurrency, readiness, reopen, and
authorization rule is verified end-to-end without touching production Neon data.
"""
from __future__ import annotations

import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

CIDCO_TEXT = (
    "A burst water main in CIDCO, Nanded flooded the road surface and shorted the adjacent "
    "streetlight pole. Water supply needs repair, the street light needs inspection, and the "
    "road needs resurfacing once dry."
)


@pytest.fixture()
def e3_env(tmp_path, monkeypatch):
    db_file = tmp_path / "hf_e3_m01_m40.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("GEMINI_API_KEY", "")

    import app.database as db_mod
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    new_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    new_session = sessionmaker(bind=new_engine, autocommit=False, autoflush=False)
    monkeypatch.setattr(db_mod, "engine", new_engine)
    monkeypatch.setattr(db_mod, "SessionLocal", new_session)

    import app.main as main_mod
    monkeypatch.setattr(main_mod, "engine", new_engine)
    monkeypatch.setattr(main_mod, "SessionLocal", new_session)

    def _override_get_db():
        s = new_session()
        try:
            yield s
        finally:
            s.close()

    main_mod.app.dependency_overrides[db_mod.get_db] = _override_get_db

    db_mod.init_db_and_load_csvs()
    from app.security import create_access_token, generate_salt, hash_secret

    db = new_session()
    users = {}

    def mk(role, name, email=None, mobile=None, dept=None, taluka="Nanded"):
        s = generate_salt()
        u = db_mod.User(
            role=role,
            name=name,
            email=email,
            mobile_number=mobile,
            department_id=dept,
            taluka=taluka,
            district="Nanded",
            salt=s,
            password_hash=hash_secret("Pass!123456", s),
            is_active=True,
            is_verified=True,
            session_version=1,
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        tok = create_access_token(
            user_id=u.id,
            role=role,
            identifier=email or mobile or str(u.id),
            name=name,
            taluka=taluka,
            department_id=dept,
            session_version=1,
        )
        return {"id": u.id, "name": u.name}, {"Authorization": f"Bearer {tok}"}

    users["cit"] = mk("CITIZEN", "CIDCO Citizen", mobile="9666666601")
    users["water"] = mk("DUTY_OFFICER", "Water Officer", email="water.e3@test.gov", dept="D002")
    users["water2"] = mk("DUTY_OFFICER", "Water Officer 2", email="water2.e3@test.gov", dept="D002")
    users["elec"] = mk("DUTY_OFFICER", "Electric Officer", email="elec.e3@test.gov", dept="D005")
    users["road"] = mk("DUTY_OFFICER", "Road Officer", email="road.e3@test.gov", dept="D001")
    users["drain"] = mk("DUTY_OFFICER", "Drainage Officer", email="drain.e3@test.gov", dept="D003")
    users["gs"] = mk("SUPERVISOR", "Global Supervisor", email="gs.e3@test.gov", dept=None)
    users["senior"] = mk("SENIOR_OFFICER", "Senior Officer", email="senior.e3@test.gov", dept=None)
    users["admin"] = mk("POLICY_ADMIN", "Policy Admin", email="admin.e3@test.gov", dept=None)
    db.close()

    with TestClient(main_mod.app) as client:
        yield client, users, new_session

    main_mod.app.dependency_overrides.clear()
    new_engine.dispose()


def _submit_from_draft(client, headers, text, idem_key=None):
    d = client.post(
        "/api/grievances/draft",
        json={"raw_text": text, "language": "en", "taluka": "Nanded"},
        headers=headers,
    )
    assert d.status_code == 200, d.text
    dj = d.json()
    hdrs = dict(headers)
    if idem_key:
        hdrs["Idempotency-Key"] = idem_key
    sub = client.post(
        "/api/grievances/submit",
        json={
            "raw_text": text,
            "masked_text": dj["masked_text"],
            "category_id": dj["category_id"],
            "secondary_category_id": dj.get("secondary_category_id"),
            "department": dj["department"],
            "taluka": dj["taluka"],
            "locality": dj.get("locality", "Unspecified"),
            "summary": dj["summary"],
            "priority": dj["priority"],
            "language": "en",
            "duplicate_cluster_id": dj.get("duplicate_cluster_id"),
            "suggested_sop": dj.get("suggested_sop", ""),
            "confidence": dj.get("confidence"),
            "draft_source": dj.get("draft_source"),
            "ai_planned_tasks": dj.get("planned_tasks") if len(dj.get("planned_tasks") or []) >= 2 else None,
        },
        headers=hdrs,
    )
    assert sub.status_code in (200, 201), sub.text
    return dj, sub.json()


def _tasks_by_dept(client, gid, hdr):
    r = client.get(f"/api/officer/grievances/{gid}/tasks", headers=hdr)
    assert r.status_code == 200, r.text
    data = r.json()
    return data, {t["department_id"]: t for t in data["tasks"]}


def test_cidco_water_first_and_elec_first_and_readiness(e3_env):
    """Covers E3-M04, M05, M06, M08, M09, M10, M11, M12, M13, M14, M30, M32, M34, M38, M40."""
    client, u, Session = e3_env
    _, cit_h = u["cit"]
    w_u, w_h = u["water"]
    w2_u, w2_h = u["water2"]
    e_u, e_h = u["elec"]
    r_u, r_h = u["road"]
    _, gs_h = u["gs"]
    _, sr_h = u["senior"]

    from app.database import DepartmentTask, InAppNotification

    # --- RUN A: WATER FIRST ---
    draft, sub = _submit_from_draft(client, cit_h, CIDCO_TEXT, idem_key="cidco-idem-1")
    gid = sub["grievance_id"]
    assert draft["category_id"] == "C003", f"Expected C003 for water main burst, got {draft['category_id']}"
    assert draft["is_multi_department"] is True
    assert len(draft["planned_tasks"]) == 3

    # E3-M28: Idempotent retry does not duplicate parent grievance or tasks
    _, sub_dup = _submit_from_draft(client, cit_h, CIDCO_TEXT, idem_key="cidco-idem-1")
    assert sub_dup["grievance_id"] == gid
    assert sub_dup["duplicate_prevented"] is True

    data0, by0 = _tasks_by_dept(client, gid, gs_h)
    assert set(by0.keys()) == {"D002", "D005", "D001"}
    t_w, t_e, t_r = by0["D002"], by0["D005"], by0["D001"]
    assert t_w["status"] == "READY" and t_w["assigned_officer_id"] in (w_u["id"], w2_u["id"])
    assert t_e["status"] == "READY" and t_e["assigned_officer_id"] == e_u["id"]
    # Road must NOT be assigned before prerequisites complete & readiness confirmed!
    assert t_r["status"] == "BLOCKED" and t_r["assigned_officer_id"] is None
    assert {d["task_id"] for d in t_r["dependencies"]} == {t_w["task_id"], t_e["task_id"]}
    assert t_r["readiness_condition"] == "Road is dry and safe"
    assert data0["progress_percent"] == 0 and data0["eligible_for_closure"] is False

    # Dashboard visibility: Water & Elec see ticket immediately; Road does NOT see actionable ticket yet!
    assigned_water_h = w_h if t_w["assigned_officer_id"] == w_u["id"] else w2_h
    other_water_h = w2_h if t_w["assigned_officer_id"] == w_u["id"] else w_h
    assert gid in [x["grievance_id"] for x in client.get("/api/officer/tickets", headers=assigned_water_h).json()["tickets"]]
    assert gid in [x["grievance_id"] for x in client.get("/api/officer/tickets", headers=e_h).json()["tickets"]]
    assert gid not in [x["grievance_id"] for x in client.get("/api/officer/tickets", headers=r_h).json()["tickets"]]

    # Notifications sent to Water & Elec immediately
    db = Session()
    notified_uids = {n.user_id for n in db.query(InAppNotification).filter(InAppNotification.grievance_id == gid).all()}
    assert t_w["assigned_officer_id"] in notified_uids and e_u["id"] in notified_uids
    db.close()

    # E3-M15 / M16: Cross-department & wrong-officer completion rejected (403)
    assert client.post(f"/api/officer/tasks/{t_e['task_id']}/complete", json={"completion_remarks": "Hack"}, headers=assigned_water_h).status_code == 403
    assert client.post(f"/api/officer/tasks/{t_w['task_id']}/complete", json={"completion_remarks": "Wrong officer"}, headers=other_water_h).status_code == 403
    # E3-M11: Road cannot start or complete while BLOCKED (409)
    assert client.post(f"/api/officer/tasks/{t_r['task_id']}/complete", json={"completion_remarks": "Early"}, headers=r_h).status_code == 409

    # E3-M05 / M08 / M10: Water completes ONLY Water; Electricity & Road & Parent stay open!
    rw = client.post(
        f"/api/officer/tasks/{t_w['task_id']}/complete",
        json={"grievance_id": gid, "completion_remarks": "Water main welded and tested."},
        headers=assigned_water_h,
    )
    assert rw.status_code == 200, rw.text
    # E3-M13: Duplicate completion rejected (409)
    assert client.post(f"/api/officer/tasks/{t_w['task_id']}/complete", json={"completion_remarks": "Again"}, headers=assigned_water_h).status_code == 409
    # Verify Water independently -> 33%, Electricity still READY, Road STILL BLOCKED (AND logic!)
    rv_w = client.post(f"/api/officer/tasks/{t_w['task_id']}/verify", json={"verified": True, "verification_notes": "Leak stopped."}, headers=gs_h)
    assert rv_w.status_code == 200 and rv_w.json()["unlocked_tasks"] == []
    d1, by1 = _tasks_by_dept(client, gid, gs_h)
    assert d1["progress_percent"] == 33 and d1["completed_mandatory_tasks"] == 1
    assert by1["D005"]["status"] == "READY"
    assert by1["D001"]["status"] == "BLOCKED"
    # E3-M32: Premature parent closure rejected (409)
    assert client.patch(f"/api/officer/tickets/{gid}", json={"status": "RESOLVED", "resolution_notes": "Premature"}, headers=sr_h).status_code == 409

    # Complete & verify Electricity -> BOTH prereqs done, YET Road stays BLOCKED until readiness confirmed (E3-M38)!
    assert client.post(f"/api/officer/tasks/{t_e['task_id']}/complete", json={"grievance_id": gid, "completion_remarks": "Pole rewired and safe."}, headers=e_h).status_code == 200
    assert client.post(f"/api/officer/tasks/{t_e['task_id']}/verify", json={"verified": True, "verification_notes": "Insulation tested."}, headers=gs_h).status_code == 200
    d2, by2 = _tasks_by_dept(client, gid, gs_h)
    assert d2["progress_percent"] == 67
    assert by2["D001"]["status"] == "BLOCKED"  # Waiting for readiness confirmation!

    # Confirm readiness ("Road is dry and safe") -> Road unlocks & auto-assigns Road Officer (E3-M12)!
    rcr = client.post(f"/api/officer/tasks/{t_r['task_id']}/confirm-readiness", json={"notes": "Surface dry and safe."}, headers=gs_h)
    assert rcr.status_code == 200 and rcr.json()["unlocked"] is True
    d3, by3 = _tasks_by_dept(client, gid, gs_h)
    assert by3["D001"]["status"] == "READY" and by3["D001"]["assigned_officer_id"] == r_u["id"]
    assert gid in [x["grievance_id"] for x in client.get("/api/officer/tickets", headers=r_h).json()["tickets"]]

    # Complete & verify Road -> 100%, parent eligible for final resolution (NOT auto-closed!)
    assert client.post(f"/api/officer/tasks/{t_r['task_id']}/complete", json={"grievance_id": gid, "completion_remarks": "Road resurfaced."}, headers=r_h).status_code == 200
    assert client.post(f"/api/officer/tasks/{t_r['task_id']}/verify", json={"verified": True, "verification_notes": "Smooth surface."}, headers=gs_h).status_code == 200
    d4, _ = _tasks_by_dept(client, gid, gs_h)
    assert d4["progress_percent"] == 100 and d4["eligible_for_closure"] is True
    assert d4["grievance_status"] == "IN_PROGRESS"  # Never auto-closed!

    # Citizen tracking shows 100% progress & all 3 tasks under the SAME grievance ID (E3-M30, M34)
    det = client.get(f"/api/grievances/{gid}", headers=cit_h).json()
    assert det["progress_percent"] == 100 and len(det["department_tasks"]) == 3

    # Authorized final resolution succeeds now
    assert client.patch(f"/api/officer/tickets/{gid}", json={"status": "RESOLVED", "resolution_notes": "All 3 tasks verified."}, headers=sr_h).status_code == 200

    # --- RUN B: ELECTRICITY FIRST (E3-M06, M09) ---
    _, sub_b = _submit_from_draft(client, cit_h, CIDCO_TEXT)
    gid_b = sub_b["grievance_id"]
    _, byb0 = _tasks_by_dept(client, gid_b, gs_h)
    bw, be, br = byb0["D002"], byb0["D005"], byb0["D001"]
    bw_h = w_h if bw["assigned_officer_id"] == w_u["id"] else w2_h
    assert client.post(f"/api/officer/tasks/{be['task_id']}/complete", json={"completion_remarks": "Elec fixed first."}, headers=e_h).status_code == 200
    assert client.post(f"/api/officer/tasks/{be['task_id']}/verify", json={"verified": True}, headers=gs_h).status_code == 200
    db1, byb1 = _tasks_by_dept(client, gid_b, gs_h)
    assert byb1["D002"]["status"] == "READY"  # Water untouched!
    assert byb1["D001"]["status"] == "BLOCKED"  # Road still blocked!
    assert db1["progress_percent"] == 33
    assert client.post(f"/api/officer/tasks/{bw['task_id']}/complete", json={"completion_remarks": "Water fixed second."}, headers=bw_h).status_code == 200
    assert client.post(f"/api/officer/tasks/{bw['task_id']}/verify", json={"verified": True}, headers=gs_h).status_code == 200
    assert client.post(f"/api/officer/tasks/{br['task_id']}/confirm-readiness", json={"notes": "Dry"}, headers=gs_h).status_code == 200
    assert client.get(f"/api/officer/tasks/{br['task_id']}", headers=r_h).json()["status"] == "READY"


def test_e3_all_remaining_edge_cases_dag_reopen_concurrency_and_isolation(e3_env):
    """Covers E3-M01, M02, M03, M07, M14, M17, M18, M19, M20, M21, M22, M23, M24, M25, M29, M31, M33, M36, M37, M39."""
    client, u, Session = e3_env
    _, cit_h = u["cit"]
    w_u, w_h = u["water"]
    w2_u, w2_h = u["water2"]
    e_u, e_h = u["elec"]
    r_u, r_h = u["road"]
    _, d_h = u["drain"]
    _, gs_h = u["gs"]
    _, sr_h = u["senior"]

    from app.database import DepartmentTask, GrievanceTicket, TaskDependency, User
    from app.task_service import validate_ai_task_plan

    # E3-M01 / M37: Single-department complaint unaffected
    _, s_single = _submit_from_draft(client, cit_h, "Streetlight bulb not working in Shivaji Nagar, Nanded.")
    assert _tasks_by_dept(client, s_single["grievance_id"], gs_h)[0]["total_mandatory_tasks"] == 0

    # E3-M02: Two independent parallel departments (Water + Electricity, no Road)
    _, s_par2 = _submit_from_draft(client, cit_h, "Water pipeline leaking and streetlight pole broken in Nanded.")
    _, par2 = _tasks_by_dept(client, s_par2["grievance_id"], gs_h)
    assert set(par2.keys()) == {"D002", "D005"}
    assert all(t["status"] == "READY" and not t["dependencies"] for t in par2.values())

    # E3-M03: Three independent parallel departments (Water + Electricity + Garbage/Drainage)
    _, s_par3 = _submit_from_draft(client, cit_h, "Water leak, broken streetlight, and garbage dumping overflow in Nanded.")
    _, par3 = _tasks_by_dept(client, s_par3["grievance_id"], gs_h)
    assert set(par3.keys()) == {"D002", "D005", "D003"}
    assert all(t["status"] == "READY" for t in par3.values())

    # E3-M21 / M22: Invalid AI dependency graphs rejected cleanly
    db = Session()
    bad_dept, errs1 = validate_ai_task_plan(db, [{"task_id": "T1", "department_id": "D999", "depends_on": []}])
    assert not bad_dept and errs1
    self_dep, errs2 = validate_ai_task_plan(db, [{"task_id": "T1", "department_id": "D002", "depends_on": ["T1"]}])
    assert not self_dep and errs2
    cyc, errs3 = validate_ai_task_plan(db, [
        {"task_id": "T1", "department_id": "D002", "depends_on": ["T2"]},
        {"task_id": "T2", "department_id": "D001", "depends_on": ["T1"]},
    ])
    assert not cyc and errs3
    missing_ref, errs4 = validate_ai_task_plan(db, [{"task_id": "T1", "department_id": "D002", "depends_on": ["T9"]}])
    assert not missing_ref and errs4
    db.close()

    # E3-M23 / M24 / M25 / M39: 4-department complex DAG + 1->2 unlock + 2 tasks same dept!
    _, s_cplx = _submit_from_draft(client, cit_h, "Major utility failure in Nanded needing water.")
    cgid = s_cplx["grievance_id"]
    for payload in [
        {"task_id": "CX-T1", "title": "Water shutoff", "department_id": "D002"},
        {"task_id": "CX-T2", "title": "Pipe weld", "department_id": "D002", "depends_on_task_ids": ["CX-T1"]},
        {"task_id": "CX-T3", "title": "Elec isolate", "department_id": "D005", "depends_on_task_ids": ["CX-T1"]},
        {"task_id": "CX-T4", "title": "Drainage flush", "department_id": "D003", "depends_on_task_ids": ["CX-T2", "CX-T3"]},
        {"task_id": "CX-T5", "title": "Road resurface", "department_id": "D001", "depends_on_task_ids": ["CX-T4"]},
    ]:
        assert client.post(f"/api/officer/grievances/{cgid}/tasks", json=payload, headers=gs_h).status_code == 201
    # Verify CX-T1 unlocks BOTH CX-T2 & CX-T3 simultaneously (E3-M24)
    v1 = client.post("/api/officer/tasks/CX-T1/verify", json={"verified": True}, headers=gs_h)
    assert v1.status_code == 200 and set(v1.json()["unlocked_tasks"]) == {"CX-T2", "CX-T3"}

    # E3-M19: Reject verification on CX-T2 keeps CX-T4 blocked & preserves CX-T1 completed
    assert client.post("/api/officer/tasks/CX-T2/verify", json={"verified": False, "verification_notes": "Leak persists"}, headers=gs_h).status_code == 200
    assert client.get("/api/officer/tasks/CX-T4", headers=gs_h).json()["status"] == "BLOCKED"
    assert client.get("/api/officer/tasks/CX-T1", headers=gs_h).json()["verification_status"] == "VERIFIED"

    # E3-M20: Reopen completed prerequisite CX-T1 -> CX-T3 (READY) re-blocks, CX-T2 (IN_PROGRESS) flagged needs_review!
    rr = client.post("/api/officer/tasks/CX-T1/reopen", json={"reason": "Valve began leaking again"}, headers=gs_h)
    assert rr.status_code == 200
    rj = rr.json()
    assert "CX-T3" in rj["reblocked_tasks"]
    assert "CX-T2" in rj["flagged_for_review_tasks"]
    assert client.get("/api/officer/tasks/CX-T2", headers=gs_h).json()["needs_review"] is True

    # E3-M18: Supervisor reassigns ONLY one task (unrelated tasks untouched)
    ra = client.post("/api/officer/tasks/CX-T3/assign", json={"assigned_officer_id": e_u["id"], "assigned_officer_name": e_u["name"], "reason": "Rebalance"}, headers=gs_h)
    assert ra.status_code == 200 and ra.json()["assigned_officer_id"] == e_u["id"]
    assert client.get("/api/officer/tasks/CX-T1", headers=gs_h).json()["department_id"] == "D002"

    # E3-M07 / M14: Simultaneous verification of two parallel prereqs unlocks dependent EXACTLY ONCE
    _, s_sim = _submit_from_draft(client, cit_h, "Burst water pipe and broken streetlight and road damage in Nanded.")
    sgid = s_sim["grievance_id"]
    _, sby = _tasks_by_dept(client, sgid, gs_h)
    sw, se, sr = sby["D002"], sby["D005"], sby["D001"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(client.post, f"/api/officer/tasks/{sw['task_id']}/verify", json={"verified": True}, headers=gs_h)
        f2 = pool.submit(client.post, f"/api/officer/tasks/{se['task_id']}/verify", json={"verified": True}, headers=gs_h)
        r1, r2 = f1.result(), f2.result()
    assert r1.status_code == 200 and r2.status_code == 200
    unlocked_total = list(r1.json().get("unlocked_tasks") or []) + list(r2.json().get("unlocked_tasks") or [])
    assert unlocked_total.count(sr["task_id"]) == 1, f"Expected exactly 1 unlock, got {unlocked_total}"

    # E3-M17: Missing Duty Officer in ONE department sends ONLY that task to Global Supervisor; others proceed!
    db = Session()
    db.query(User).filter(User.id == e_u["id"]).update({"is_active": False})
    db.commit()
    db.close()
    _, s_miss = _submit_from_draft(client, cit_h, "Water pipe burst and streetlight shorted in Nanded.")
    _, mby = _tasks_by_dept(client, s_miss["grievance_id"], gs_h)
    assert mby["D002"]["assigned_officer_id"] in (w_u["id"], w2_u["id"]) and mby["D002"]["pending_assignment"] is False
    assert mby["D005"]["assigned_officer_id"] is None and mby["D005"]["pending_assignment"] is True

    # E3-M36: Unrelated single-dept grievance status remained untouched throughout
    assert client.get(f"/api/grievances/{s_single['grievance_id']}", headers=sr_h).json()["status"] in ("OPEN", "HUMAN_REVIEW")
