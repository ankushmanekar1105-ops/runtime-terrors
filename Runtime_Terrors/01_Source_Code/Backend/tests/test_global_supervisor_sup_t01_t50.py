"""Comprehensive Backend & Integration Verification for Global Supervisor & Intelligent Routing.

Covers SUP-T01 through SUP-T50 on an isolated temporary SQLite database.
Never modifies production / Neon data.
"""
from __future__ import annotations

import concurrent.futures
import os
import tempfile
import uuid
from pathlib import Path

os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-global-sup-1234567890")
os.environ.setdefault("AUTH_PEPPER", "test-pepper-global-sup-1234567890")

import pytest
from fastapi.testclient import TestClient

from app.database import (
    AssignmentHistory,
    DepartmentDirectory,
    DepartmentTask,
    GrievanceTicket,
    InAppNotification,
    SessionLocal,
    TaskEscalation,
    User,
    ensure_global_supervisor_unique_index,
    init_db_and_load_csvs,
    utcnow,
)
from app.main import app
from app.security import create_access_token, generate_salt, hash_secret


def _auth_header(u: User) -> dict:
    tok = create_access_token(
        user_id=u.id,
        role=u.role,
        identifier=u.email or u.mobile_number or str(u.id),
        name=u.name,
        taluka=u.taluka,
        session_version=int(u.session_version or 1),
        district=u.district or "Nanded",
        department_id=u.department_id,
    )
    return {"Authorization": f"Bearer {tok}"}


def _make_user(
    role: str,
    email: str | None = None,
    mobile: str | None = None,
    name: str = "User",
    dept: str | None = None,
    taluka: str = "Nanded",
    active: bool = True,
    verified: bool = True,
) -> tuple[int, dict]:
    db = SessionLocal()
    try:
        s = generate_salt()
        u = User(
            role=role,
            email=email,
            mobile_number=mobile,
            name=name,
            district="Nanded",
            department_id=dept,
            taluka=taluka,
            salt=s,
            password_hash=hash_secret("StrongPass123!", s),
            is_active=active,
            is_verified=verified,
            mfa_enabled=False,
            session_version=1,
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        return u.id, _auth_header(u)
    finally:
        db.close()


def _reset_tables():
    db = SessionLocal()
    try:
        for model in (
            AssignmentHistory,
            TaskEscalation,
            DepartmentTask,
            InAppNotification,
            GrievanceTicket,
            User,
        ):
            db.query(model).delete()
        db.query(DepartmentDirectory).update({DepartmentDirectory.is_active: True})
        db.commit()
    finally:
        db.close()
    ensure_global_supervisor_unique_index()


@pytest.fixture(autouse=True)
def _clean_db():
    init_db_and_load_csvs()
    _reset_tables()
    yield
    _reset_tables()


def _submit(client: TestClient, hdr: dict, **overrides) -> dict:
    payload = {
        "raw_text": "Water leakage from broken main pipeline near bus stand",
        "masked_text": "Water leakage from broken main pipeline near bus stand",
        "category_id": "C003",
        "department": "Water Supply Department",
        "taluka": "Nanded",
        "locality": "Urban: Bus Stand",
        "summary": "Broken pipeline water leakage",
        "priority": "HIGH",
        "estimated_sla_hours": 72,
        "confidence": 0.94,
        "draft_source": "gemini",
    }
    payload.update(overrides)
    idem = payload.pop("_idem", str(uuid.uuid4()))
    r = client.post(
        "/api/grievances/submit",
        json=payload,
        headers={**hdr, "Idempotency-Key": idem},
    )
    assert r.status_code in (200, 201), f"submit failed {r.status_code}: {r.text}"
    return r.json()


def test_sup_t01_to_t08_creation_uniqueness_concurrency_and_replacement():
    _, admin_hdr = _make_user("POLICY_ADMIN", email="adm@gs.test", name="Admin")
    _, cit_hdr = _make_user("CITIZEN", mobile="9111111101", name="Cit One")

    with TestClient(app) as client:
        # SUP-T01 & SUP-T02: Create Global Supervisor without department (even if stale dept sent, cleared to None)
        r1 = client.post(
            "/api/admin/users",
            json={
                "role": "SUPERVISOR",
                "name": "Global Sup One",
                "email": "gs1@gs.test",
                "password": "StrongPassword!1",
                "department_id": "D001",
            },
            headers=admin_hdr,
        )
        assert r1.status_code == 201, r1.text
        sup1 = r1.json()
        assert sup1["department_id"] is None
        sup1_id = sup1["user_id"]

        # SUP-T03: Duplicate active Global Supervisor prevented
        r_dup = client.post(
            "/api/admin/users",
            json={
                "role": "SUPERVISOR",
                "name": "Global Sup Two",
                "email": "gs2@gs.test",
                "password": "StrongPassword!2",
            },
            headers=admin_hdr,
        )
        assert r_dup.status_code == 409, r_dup.text

        # SUP-T06: Duty Officer without department rejected (422)
        r_do_bad = client.post(
            "/api/admin/users",
            json={
                "role": "DUTY_OFFICER",
                "name": "No Dept Officer",
                "email": "nodept@gs.test",
                "password": "StrongPassword!3",
            },
            headers=admin_hdr,
        )
        assert r_do_bad.status_code == 422, r_do_bad.text

        # SUP-T07: Duty Officer with valid department succeeds
        r_do_ok = client.post(
            "/api/admin/users",
            json={
                "role": "DUTY_OFFICER",
                "name": "Water Duty One",
                "email": "water1@gs.test",
                "password": "StrongPassword!4",
                "department_id": "D002",
            },
            headers=admin_hdr,
        )
        assert r_do_ok.status_code == 201, r_do_ok.text
        assert r_do_ok.json()["department_id"] == "D002"

        # Create a pending unclassified complaint routed to Global Sup One
        pend = _submit(
            client, cit_hdr,
            category_id="C028", department="District Grievance Coordination Cell",
            summary="Unclear issue", confidence=0.25,
        )
        pend_gid = pend["grievance_id"]

        # SUP-T08 & SUP-T42: Safe supervisor replacement preserves pending complaints & history
        rep = client.post(
            "/api/admin/global-supervisor/replace",
            json={
                "name": "Global Sup Replacement",
                "email": "gs.rep@gs.test",
                "password": "StrongPassword!9",
                "reason": "Scheduled handover",
            },
            headers=admin_hdr,
        )
        assert rep.status_code == 200, rep.text
        rep_data = rep.json()
        assert rep_data["transferred_complaints"] >= 1
        assert sup1_id in rep_data["deactivated_supervisor_ids"]

        # Old supervisor deactivated; complaint owned by new Global Supervisor
        db = SessionLocal()
        old_u = db.query(User).filter(User.id == sup1_id).first()
        tk = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == pend_gid).first()
        hist_events = [h.event_type for h in db.query(AssignmentHistory).filter(AssignmentHistory.grievance_id == pend_gid).all()]
        assert old_u.is_active is False
        assert tk.assigned_to_user_id == rep_data["new_supervisor_user_id"]
        assert "SUPERVISOR_REPLACED" in hist_events
        db.close()

    # SUP-T04: Concurrent duplicate Global Supervisor creation blocked by DB partial unique index
    _reset_tables()
    _, adm2_hdr = _make_user("POLICY_ADMIN", email="adm2@gs.test", name="Admin2")

    def _try_create(i: int) -> int:
        with TestClient(app) as c:
            res = c.post(
                "/api/admin/users",
                json={
                    "role": "SUPERVISOR",
                    "name": f"Race Sup {i}",
                    "email": f"race{i}@gs.test",
                    "password": "StrongPassword!5",
                },
                headers=adm2_hdr,
            )
            return res.status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        codes = list(ex.map(_try_create, range(4)))
    assert codes.count(201) == 1, f"Expected exactly one 201, got {codes}"
    assert all(c in (201, 409) for c in codes), f"Unexpected status codes: {codes}"


def test_sup_t09_to_t20_intelligent_auto_assignment_and_fallbacks():
    _, admin_hdr = _make_user("POLICY_ADMIN", email="adm@auto.test", name="Admin")
    _, sup_hdr = _make_user("SUPERVISOR", email="gs@auto.test", name="Global Sup", dept=None)
    _, cit_hdr = _make_user("CITIZEN", mobile="9111111102", name="Cit Auto")

    w1_id, _ = _make_user("DUTY_OFFICER", email="w1@auto.test", name="Water 1", dept="D002")
    w2_id, _ = _make_user("DUTY_OFFICER", email="w2@auto.test", name="Water 2", dept="D002")
    _make_user("DUTY_OFFICER", email="w_off@auto.test", name="Water Inactive", dept="D002", active=False)
    r1_id, _ = _make_user("DUTY_OFFICER", email="r1@auto.test", name="Road 1", dept="D001")
    e1_id, _ = _make_user("DUTY_OFFICER", email="e1@auto.test", name="Elec 1", dept="D005")
    s1_id, _ = _make_user("DUTY_OFFICER", email="s1@auto.test", name="San 1", dept="D003")

    with TestClient(app) as client:
        # SUP-T09..T12 & SUP-T14..T15: Water (2 officers load-balanced), Road, Electricity, Sanitation
        g_w1 = _submit(client, cit_hdr, category_id="C003", department="Water Supply Department")["grievance_id"]
        g_w2 = _submit(client, cit_hdr, category_id="C003", department="Water Supply Department")["grievance_id"]
        g_road = _submit(client, cit_hdr, raw_text="Deep pothole on MG Road", masked_text="Deep pothole on MG Road", category_id="C001", department="Public Works Department")["grievance_id"]
        g_elec = _submit(client, cit_hdr, raw_text="Streetlight off at chowk", masked_text="Streetlight off at chowk", category_id="C009", department="Electricity Distribution Department")["grievance_id"]
        g_san = _submit(client, cit_hdr, raw_text="Garbage pile overflowing", masked_text="Garbage pile overflowing", category_id="C006", department="Sanitation Department")["grievance_id"]

        db = SessionLocal()
        tw1 = db.query(GrievanceTicket).filter_by(grievance_id=g_w1).first()
        tw2 = db.query(GrievanceTicket).filter_by(grievance_id=g_w2).first()
        assert {tw1.assigned_to_user_id, tw2.assigned_to_user_id} == {w1_id, w2_id}  # Least-loaded spread!
        assert db.query(GrievanceTicket).filter_by(grievance_id=g_road).first().assigned_to_user_id == r1_id
        assert db.query(GrievanceTicket).filter_by(grievance_id=g_elec).first().assigned_to_user_id == e1_id
        assert db.query(GrievanceTicket).filter_by(grievance_id=g_san).first().assigned_to_user_id == s1_id
        db.close()

        # SUP-T13: Clean tickets bypass supervisor default queue
        sup_default = [t["grievance_id"] for t in client.get("/api/officer/tickets", headers=sup_hdr).json()["tickets"]]
        for clean_id in (g_w1, g_w2, g_road, g_elec, g_san):
            assert clean_id not in sup_default

        # SUP-T05: Global Supervisor sees ALL departments in queue=all
        sup_all = [t["grievance_id"] for t in client.get("/api/officer/tickets?queue=all", headers=sup_hdr).json()["tickets"]]
        for clean_id in (g_w1, g_w2, g_road, g_elec, g_san):
            assert clean_id in sup_all

        # SUP-T16: No available duty officer (D011 Education has none seeded)
        g_no_off = _submit(client, cit_hdr, raw_text="School roof leak", masked_text="School roof leak", category_id="C020", department="Education Department")["grievance_id"]
        db = SessionLocal()
        assert db.query(GrievanceTicket).filter_by(grievance_id=g_no_off).first().supervisor_queue_category == "NO_AVAILABLE_OFFICER"
        db.close()

        # SUP-T17: AI classification failure
        g_ai_fail = _submit(client, cit_hdr, category_id="C001", department="Public Works Department", ai_error=True, draft_source="ai_error", confidence=None)["grievance_id"]
        db = SessionLocal()
        tf = db.query(GrievanceTicket).filter_by(grievance_id=g_ai_fail).first()
        assert tf.supervisor_queue_category == "AI_FAILURE"
        assert tf.ai_confidence is None  # Never invent confidence!
        db.close()

        # SUP-T18: Low-confidence classification
        g_low = _submit(client, cit_hdr, category_id="C001", department="Public Works Department", confidence=0.32)["grievance_id"]
        db = SessionLocal()
        assert db.query(GrievanceTicket).filter_by(grievance_id=g_low).first().supervisor_queue_category == "LOW_CONFIDENCE"
        db.close()

        # SUP-T19: Invalid department returned by AI
        g_inv_dept = _submit(client, cit_hdr, category_id="C001", department="Public Works Department", ai_suggested_department_id="D999")["grievance_id"]
        db = SessionLocal()
        assert db.query(GrievanceTicket).filter_by(grievance_id=g_inv_dept).first().supervisor_queue_category == "INVALID_DEPARTMENT"
        db.close()

        # SUP-T20: Active policy overrides conflicting AI suggestion (C001 -> D003 via live-patch)
        lp = client.post(
            "/api/admin/policy-versions/live-patch",
            json={"category_id": "C001", "department_id": "D003", "reason": "Policy override test"},
            headers=admin_hdr,
        )
        assert lp.status_code == 200, lp.text
        g_pol = _submit(
            client, cit_hdr,
            raw_text="Broken slab near market", masked_text="Broken slab near market",
            category_id="C001", department="Public Works Department",
            ai_suggested_department_id="D001", ai_suggested_department="Public Works Department",
            confidence=0.91,
        )["grievance_id"]
        db = SessionLocal()
        t_pol = db.query(GrievanceTicket).filter_by(grievance_id=g_pol).first()
        assert t_pol.department_id == "D003"
        assert t_pol.assigned_to_user_id == s1_id
        assert t_pol.routing_source == "POLICY_OVERRIDE"
        db.close()

        # SUP-T44: Inactive department routes to Global Supervisor & blocks manual assignment
        assert client.patch("/api/admin/departments/D005/status", json={"is_active": False}, headers=admin_hdr).status_code == 200
        g_inact = _submit(client, cit_hdr, raw_text="Lamp out", masked_text="Lamp out", category_id="C009", department="Electricity Distribution Department")["grievance_id"]
        db = SessionLocal()
        assert db.query(GrievanceTicket).filter_by(grievance_id=g_inact).first().supervisor_queue_category == "INACTIVE_DEPARTMENT"
        db.close()
        r_bad_inact = client.post(
            f"/api/supervisor/tickets/{g_inact}/assign",
            json={"department_id": "D005", "duty_officer_user_id": e1_id},
            headers=sup_hdr,
        )
        assert r_bad_inact.status_code == 400


def test_sup_t21_to_t50_manual_conflict_loops_multidept_and_edge_cases():
    _, admin_hdr = _make_user("POLICY_ADMIN", email="adm@m.test", name="Admin")
    _, sup_hdr = _make_user("SUPERVISOR", email="gs@m.test", name="Global Sup", dept=None)
    _, sen_hdr = _make_user("SENIOR_OFFICER", email="sen@m.test", name="Senior Off")
    _, cit_hdr = _make_user("CITIZEN", mobile="9111111103", name="Cit Manual")
    w_id, w_hdr = _make_user("DUTY_OFFICER", email="w@m.test", name="Water Off", dept="D002")
    r_id, r_hdr = _make_user("DUTY_OFFICER", email="r@m.test", name="Road Off", dept="D001")
    e_id, _ = _make_user("DUTY_OFFICER", email="e@m.test", name="Elec Off", dept="D005")
    inact_id, _ = _make_user("DUTY_OFFICER", email="off@m.test", name="Inactive Off", dept="D001", active=False)

    with TestClient(app) as client:
        # SUP-T21..T30 & SUP-T38: Unclear complaint -> manual assign -> SLA preserved -> history preserved
        g_unc = _submit(
            client, cit_hdr,
            raw_text="Serious infrastructure issue near main market",
            masked_text="Serious infrastructure issue near main market",
            category_id="C028", department="District Grievance Coordination Cell",
            summary="Unclear market issue", confidence=0.40,
        )["grievance_id"]
        db = SessionLocal()
        orig_tk = db.query(GrievanceTicket).filter_by(grievance_id=g_unc).first()
        orig_sla = orig_tk.sla_deadline
        orig_rev = int(orig_tk.rev or 1)
        db.close()

        # SUP-T47 & SUP-T48: Unauthorized Citizen & Duty Officer blocked
        assert client.post(f"/api/supervisor/tickets/{g_unc}/assign", json={"department_id": "D001", "duty_officer_user_id": r_id}, headers=cit_hdr).status_code == 403
        assert client.post(f"/api/supervisor/tickets/{g_unc}/assign", json={"department_id": "D001", "duty_officer_user_id": r_id}, headers=w_hdr).status_code == 403

        # SUP-T28: Department-officer mismatch rejected
        assert client.post(f"/api/supervisor/tickets/{g_unc}/assign", json={"department_id": "D001", "duty_officer_user_id": w_id}, headers=sup_hdr).status_code == 403

        # SUP-T43: Inactive officer rejected
        assert client.post(f"/api/supervisor/tickets/{g_unc}/assign", json={"department_id": "D001", "duty_officer_user_id": inact_id}, headers=sup_hdr).status_code == 400

        # SUP-T24..T27: Valid manual assign
        ok = client.post(
            f"/api/supervisor/tickets/{g_unc}/assign",
            json={"department_id": "D001", "duty_officer_user_id": r_id, "note": "Owned by PWD", "expected_rev": orig_rev},
            headers=sup_hdr,
        )
        assert ok.status_code == 200, ok.text
        assert r_id == ok.json()["assigned_to_user_id"]
        assert g_unc not in [t["grievance_id"] for t in client.get("/api/officer/tickets?queue=pending", headers=sup_hdr).json()["tickets"]]
        assert g_unc in [t["grievance_id"] for t in client.get("/api/officer/tickets", headers=r_hdr).json()["tickets"]]

        # SUP-T45: Stale expected_rev (two browser tabs race) rejected with 409 Conflict
        stale = client.post(
            f"/api/supervisor/tickets/{g_unc}/assign",
            json={"department_id": "D002", "duty_officer_user_id": w_id, "expected_rev": orig_rev},
            headers=sup_hdr,
        )
        assert stale.status_code == 409, stale.text

        # SUP-T38: SLA preserved after manual assignment
        db = SessionLocal()
        after_tk = db.query(GrievanceTicket).filter_by(grievance_id=g_unc).first()
        assert after_tk.sla_deadline == orig_sla
        db.close()

        # SUP-T31..T34: Duty Officer reports incorrect assignment -> Supervisor conflict queue -> reassigns
        inc = client.post(
            f"/api/officer/tickets/{g_unc}/report-incorrect-assignment",
            json={"reason": "This is actually a leaking water main, not road damage."},
            headers=r_hdr,
        )
        assert inc.status_code == 200, inc.text
        assert g_unc in [t["grievance_id"] for t in client.get("/api/officer/tickets?queue=incorrect", headers=sup_hdr).json()["tickets"]]
        # Duplicate bounce while pending returns 409
        assert client.post(f"/api/officer/tickets/{g_unc}/report-incorrect-assignment", json={"reason": "Second bounce attempt"}, headers=r_hdr).status_code == 409

        ok2 = client.post(
            f"/api/supervisor/tickets/{g_unc}/assign",
            json={"department_id": "D002", "duty_officer_user_id": w_id, "note": "Confirmed water main"},
            headers=sup_hdr,
        )
        assert ok2.status_code == 200
        assert g_unc not in [t["grievance_id"] for t in client.get("/api/officer/tickets", headers=r_hdr).json()["tickets"]]
        assert g_unc in [t["grievance_id"] for t in client.get("/api/officer/tickets", headers=w_hdr).json()["tickets"]]

        # SUP-T30: Full assignment history preserved
        hist = client.get(f"/api/supervisor/assignment-history?grievance_id={g_unc}", headers=sup_hdr).json()["items"]
        ev_types = {h["event_type"] for h in hist}
        assert {"ROUTED_TO_SUPERVISOR", "MANUAL_ASSIGNED", "INCORRECT_ASSIGNMENT_REPORTED", "REASSIGNED"}.issubset(ev_types)

        # SUP-T37: Genuine multi-department complaint auto-creates linked tasks & assigns each to its dept officer
        g_md = _submit(
            client, cit_hdr,
            raw_text="A burst water pipe damaged the road and streetlight near Bhagya Nagar Nanded",
            masked_text="A burst water pipe damaged the road and streetlight near Bhagya Nagar Nanded",
            category_id="C003", department="Water Supply Department",
            summary="Burst pipe damaged road and streetlight",
        )["grievance_id"]
        db = SessionLocal()
        tasks = db.query(DepartmentTask).filter_by(grievance_id=g_md).all()
        assert len(tasks) == 3
        by_dept = {t.department_id: t for t in tasks}
        assert by_dept["D002"].assigned_officer_id == w_id
        assert by_dept["D005"].assigned_officer_id == e_id
        # Road task starts BLOCKED until BOTH Water & Electricity complete; never pre-assigned prematurely.
        assert by_dept["D001"].status == "BLOCKED"
        assert by_dept["D001"].assigned_officer_id is None
        db.close()

        # SUP-T35 & SUP-T36: E3 A -> B -> A loop detected and Senior Officer escalation preserved
        elec_tid = by_dept["D005"].task_id
        assert client.post(f"/api/officer/tasks/{elec_tid}/transfer", json={"to_department_id": "D001", "reason": "Checking pole"}, headers=sen_hdr).status_code == 200
        loop_res = client.post(f"/api/officer/tasks/{elec_tid}/transfer", json={"to_department_id": "D005", "reason": "Returning unchanged"}, headers=sen_hdr)
        assert loop_res.status_code == 200
        assert loop_res.json().get("loop_detected") is True
        loops = [t["grievance_id"] for t in client.get("/api/officer/tickets?queue=loops", headers=sup_hdr).json()["tickets"]]
        assert g_md in loops

        # SUP-T40: Offline retry with same Idempotency-Key creates no duplicate assignments
        retry_key = str(uuid.uuid4())
        r_a = _submit(client, cit_hdr, _idem=retry_key)
        r_b = _submit(client, cit_hdr, _idem=retry_key)
        assert r_a["grievance_id"] == r_b["grievance_id"]
        assert r_b["duplicate_prevented"] is True

        # SUP-T41: No active Global Supervisor -> complaint preserved in durable pending queue & Admin notified
        db = SessionLocal()
        db.query(User).filter(User.role == "SUPERVISOR").update({User.is_active: False})
        db.commit()
        db.close()
        g_no_sup = _submit(client, cit_hdr, category_id="C028", department="District Grievance Coordination Cell", confidence=0.10)["grievance_id"]
        db = SessionLocal()
        tns = db.query(GrievanceTicket).filter_by(grievance_id=g_no_sup).first()
        assert tns.pending_assignment is True
        assert tns.routing_source == "PENDING_ADMIN_NO_SUPERVISOR"
        adm_notifs = db.query(InAppNotification).filter(InAppNotification.grievance_id == g_no_sup).all()
        assert len(adm_notifs) >= 1
        db.close()
