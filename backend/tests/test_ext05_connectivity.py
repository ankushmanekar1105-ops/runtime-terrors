"""
Automated tests for Extension 05: Silent Citizens and Poor Connectivity.

Covers:
- Demo A & B: Offline retry & duplicate grievance prevention via Idempotency-Key
- Demo C: Officer follow-up, configurable reminders, silence != resolution, urgent vs general escalation
- Demo D: Authenticated & guest unfinished draft save/resume/delete (distinct from submitted grievances)
- RBAC & citizen reply flow
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

os.environ["DATABASE_URL"] = f"sqlite:///{(BACKEND_DIR / 'tests' / '_test_ext05.db').as_posix()}"

from app.database import (  # noqa: E402
    Base,
    CategoryMaster,
    CitizenDraft,
    GrievanceTicket,
    InAppNotification,
    ReminderLog,
    SessionLocal,
    User,
    engine,
    init_db_and_load_csvs,
)
from app.main import app  # noqa: E402
from app.security import create_access_token, generate_salt, hash_secret  # noqa: E402


@pytest.fixture()
def ext05_env():
    Base.metadata.drop_all(bind=engine)
    init_db_and_load_csvs()
    db = SessionLocal()

    s1, s2, s3 = generate_salt(), generate_salt(), generate_salt()
    c1 = User(role="CITIZEN", mobile_number="9111111111", name="Citizen A", taluka="Nanded", salt=s1, password_hash=hash_secret("1234", s1))
    c2 = User(role="CITIZEN", mobile_number="9222222222", name="Citizen B", taluka="Nanded", salt=s2, password_hash=hash_secret("1234", s2))
    off = User(role="OFFICER", email="ext05.officer@nanded.gov.in", name="Officer E5", taluka="Nanded", salt=s3, password_hash=hash_secret("Pass1234!", s3))
    db.add_all([c1, c2, off])
    db.commit()
    for u in (c1, c2, off):
        db.refresh(u)

    if db.query(CategoryMaster).filter(CategoryMaster.category_id == "C001").count() == 0:
        db.add(CategoryMaster(category_id="C001", category_name="Roads", subcategory_name="Potholes", department_id="D001", department_name="Public Works Department", sla_days=5, default_priority="HIGH", auto_resolve_eligible=True))
        db.commit()

    tokens = {
        "c1": create_access_token(c1.id, "CITIZEN", c1.mobile_number, c1.name, c1.taluka),
        "c2": create_access_token(c2.id, "CITIZEN", c2.mobile_number, c2.name, c2.taluka),
        "off": create_access_token(off.id, "OFFICER", off.email, off.name, off.taluka),
    }
    db.close()
    return TestClient(app), tokens


def _h(tok: str, extra: dict | None = None) -> dict[str, str]:
    base = {"Authorization": f"Bearer {tok}"}
    if extra:
        base.update(extra)
    return base


def test_demo_a_and_b_idempotent_retry_prevents_duplicate_grievances(ext05_env):
    client, tok = ext05_env
    idem_key = "idem-demo-b-retry-001"
    payload = {
        "raw_text": "Broken water pipe leaking on Ward 4 main road for 3 days.",
        "category_id": "C001",
        "department": "Public Works Department",
        "taluka": "Nanded",
        "summary": "Broken water pipe leaking on Ward 4 main road.",
        "priority": "MEDIUM",
        "estimated_sla_hours": 72,
        "locality": "Urban: Ward 4",
    }

    # First submission creates grievance
    r1 = client.post("/api/grievances/submit", headers=_h(tok["c1"], {"Idempotency-Key": idem_key}), json=payload)
    assert r1.status_code == 201, r1.text
    b1 = r1.json()
    assert b1["duplicate_prevented"] is False
    gid = b1["grievance_id"]

    # Retry with exact same Idempotency-Key (simulating dropped response & reconnect retry)
    r2 = client.post("/api/grievances/submit", headers=_h(tok["c1"], {"Idempotency-Key": idem_key}), json=payload)
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["duplicate_prevented"] is True
    assert b2["grievance_id"] == gid

    # Confirm only 1 DB record exists
    db = SessionLocal()
    count = db.query(GrievanceTicket).filter(GrievanceTicket.idempotency_key == idem_key).count()
    db.close()
    assert count == 1

    # Another citizen cannot reuse the same idempotency key
    r3 = client.post("/api/grievances/submit", headers=_h(tok["c2"], {"Idempotency-Key": idem_key}), json=payload)
    assert r3.status_code == 409


def test_demo_c_silent_citizen_reminders_and_non_punitive_escalation(ext05_env):
    client, tok = ext05_env

    # Create a MEDIUM priority ticket
    r_sub = client.post("/api/grievances/submit", headers=_h(tok["c1"], {"Idempotency-Key": "idem-demo-c-med"}), json={
        "raw_text": "Streetlight flickering near Ward 6 junction.",
        "category_id": "C001",
        "department": "Public Works Department",
        "taluka": "Nanded",
        "summary": "Streetlight flickering near Ward 6 junction.",
        "priority": "MEDIUM",
        "estimated_sla_hours": 120,
        "locality": "Urban: Ward 6",
    })
    assert r_sub.status_code == 201
    gid = r_sub.json()["grievance_id"]

    # Officer sends follow-up request requiring citizen reply
    r_fu = client.post(
        f"/api/officer/tickets/{gid}/followup",
        headers=_h(tok["off"]),
        json={"message_type": "INFO_REQUEST", "message_text": "Please share the nearest pole number.", "requires_response": True},
    )
    assert r_fu.status_code == 200
    assert r_fu.json()["awaiting_citizen_reply"] is True

    # Citizen does NOT reply -> simulate +24h sweep -> Reminder #1
    sw1 = client.post("/api/system/check-followups", headers=_h(tok["off"]), json={"simulate_hours_forward": 24})
    assert sw1.status_code == 200
    assert gid in sw1.json()["reminders_sent_to"]

    # Citizen still silent -> simulate +48h sweep -> Reminder #2 + Escalated after max reminders
    sw2 = client.post("/api/system/check-followups", headers=_h(tok["off"]), json={"simulate_hours_forward": 48})
    assert sw2.status_code == 200
    assert gid in sw2.json()["reminders_sent_to"]
    assert gid in sw2.json()["escalated_tickets"]

    # Simulate +72h sweep -> idempotent (no duplicate escalation or extra reminders beyond max)
    sw3 = client.post("/api/system/check-followups", headers=_h(tok["off"]), json={"simulate_hours_forward": 72})
    assert sw3.status_code == 200
    assert sw3.json()["escalated_count"] == 0

    detail = client.get(f"/api/grievances/{gid}", headers=_h(tok["off"])).json()
    assert detail["status"] == "HUMAN_REVIEW"
    assert detail["status"] not in ("RESOLVED", "CLOSED")
    assert detail["priority"] == "MEDIUM"  # Silence does not inflate priority to CRITICAL
    assert detail["needs_human_attention"] is True
    assert detail["reminder_count"] >= 2
    assert len(detail["reminders"]) >= 2
    assert len(detail["escalations"]) >= 1

    # Citizen notifications received reminders + follow-up
    notifs = client.get("/api/notifications/my", headers=_h(tok["c1"])).json()
    assert notifs["unread_count"] >= 3

    # Citizen finally replies -> clears awaiting_citizen_reply
    r_rep = client.post(f"/api/grievances/{gid}/reply", headers=_h(tok["c1"]), json={"message_text": "Pole #14 near Hanuman Temple."})
    assert r_rep.status_code == 200
    assert r_rep.json()["awaiting_citizen_reply"] is False

    # Officer overview shows accurate counts
    ov = client.get("/api/officer/connectivity-overview", headers=_h(tok["off"])).json()
    assert ov["counts"]["total_reminders_sent"] >= 2
    assert ov["counts"]["total_escalations"] >= 1


def test_urgent_case_escalation_separate_from_silence(ext05_env):
    client, tok = ext05_env
    r_sub = client.post("/api/grievances/submit", headers=_h(tok["c1"], {"Idempotency-Key": "idem-urgent-01"}), json={
        "raw_text": "Live exposed high-voltage wire fallen near school gate.",
        "category_id": "C001",
        "department": "Public Works Department",
        "taluka": "Nanded",
        "summary": "Exposed live wire near school gate.",
        "priority": "CRITICAL",
        "estimated_sla_hours": 24,
        "locality": "Urban: Ward 2",
    })
    gid = r_sub.json()["grievance_id"]

    # +12h sweep flags CRITICAL pending complaint for urgent human attention
    sw = client.post("/api/system/check-followups", headers=_h(tok["off"]), json={"simulate_hours_forward": 12})
    assert sw.status_code == 200
    assert gid in sw.json()["escalated_tickets"]

    detail = client.get(f"/api/grievances/{gid}", headers=_h(tok["off"])).json()
    assert detail["needs_human_attention"] is True
    assert any(e["reason_code"] == "EMERGENCY_SAFETY" for e in detail["escalations"])


def test_demo_d_draft_save_resume_delete_and_rbac(ext05_env):
    client, tok = ext05_env

    # Save unfinished draft for citizen
    r_save = client.post("/api/grievances/drafts", headers=_h(tok["c1"]), json={
        "language": "en",
        "taluka": "Nanded",
        "category_id": "C001",
        "area_type": "Urban",
        "locality": "Ward 9 market",
        "raw_text": "Large garbage pile uncollected for 4 days",
        "attachment_meta": {"name": "garbage.jpg", "size": 12040},
    })
    assert r_save.status_code in (200, 201), r_save.text
    draft_id = r_save.json()["draft_id"]
    assert draft_id.startswith("DRF-")

    # Draft is NOT treated as an officially submitted grievance
    mine = client.get("/api/grievances/my", headers=_h(tok["c1"])).json()
    assert mine["total"] == 0

    # Citizen returns later -> resumes draft
    drafts = client.get("/api/grievances/drafts", headers=_h(tok["c1"])).json()
    assert len(drafts) == 1
    assert drafts[0]["raw_text"] == "Large garbage pile uncollected for 4 days"
    assert drafts[0]["attachment_meta"]["name"] == "garbage.jpg"

    # Guest draft save/list/delete
    guest_tok = "guest-demo-token-123456"
    r_g = client.post("/api/grievances/drafts/guest", json={
        "client_token": guest_tok,
        "raw_text": "Guest unfinished report",
    })
    assert r_g.status_code in (200, 201)
    g_id = r_g.json()["draft_id"]
    assert len(client.get(f"/api/grievances/drafts/guest/{guest_tok}").json()) == 1
    assert client.delete(f"/api/grievances/drafts/guest/{guest_tok}/{g_id}").status_code == 200

    # Delete citizen draft
    assert client.delete(f"/api/grievances/drafts/{draft_id}", headers=_h(tok["c1"])).status_code == 200
    assert client.get("/api/grievances/drafts", headers=_h(tok["c1"])).json() == []

    # RBAC: citizen cannot trigger officer sweep or overview
    assert client.post("/api/system/check-followups", headers=_h(tok["c1"]), json={}).status_code == 403
    assert client.get("/api/officer/connectivity-overview", headers=_h(tok["c1"])).status_code == 403


def test_idempotency_payload_conflict_and_role_scoped_detail_access(ext05_env):
    import concurrent.futures

    client, tok = ext05_env
    db = SessionLocal()
    if db.query(CategoryMaster).filter(CategoryMaster.category_id == "C002").count() == 0:
        db.add(CategoryMaster(category_id="C002", category_name="Water", subcategory_name="Leakage", department_id="D002", department_name="Water Supply", sla_days=3, default_priority="HIGH", auto_resolve_eligible=False))

    s_duty, s_sen, s_out = generate_salt(), generate_salt(), generate_salt()
    duty = User(role="DUTY_OFFICER", email="duty.scope@nanded.gov.in", name="Duty D001", district="Nanded", department_id="D001", taluka="Nanded", salt=s_duty, password_hash=hash_secret("Pass1234!", s_duty))
    senior = User(role="SENIOR_OFFICER", email="senior.scope@nanded.gov.in", name="Senior All", district="Nanded", taluka="Nanded", salt=s_sen, password_hash=hash_secret("Pass1234!", s_sen))
    out_duty = User(role="DUTY_OFFICER", email="duty.other@nanded.gov.in", name="Duty D002", district="Nanded", department_id="D002", taluka="Bhokar", salt=s_out, password_hash=hash_secret("Pass1234!", s_out))
    db.add_all([duty, senior, out_duty])
    db.commit()
    for u in (duty, senior, out_duty):
        db.refresh(u)
    t_duty = create_access_token(duty.id, "DUTY_OFFICER", duty.email, duty.name, duty.taluka)
    t_sen = create_access_token(senior.id, "SENIOR_OFFICER", senior.email, senior.name, senior.taluka)
    t_out = create_access_token(out_duty.id, "DUTY_OFFICER", out_duty.email, out_duty.name, out_duty.taluka)
    db.close()

    base_payload = {
        "raw_text": "Open manhole near Ward 3 school lane.",
        "category_id": "C001",
        "department": "Public Works Department",
        "taluka": "Nanded",
        "summary": "Open manhole near Ward 3.",
        "priority": "HIGH",
        "estimated_sla_hours": 48,
    }
    idem = "idem-conflict-check-01"
    r1 = client.post("/api/grievances/submit", headers=_h(tok["c1"], {"Idempotency-Key": idem}), json=base_payload)
    assert r1.status_code == 201
    gid = r1.json()["grievance_id"]

    # Same key + identical payload -> 200 duplicate_prevented=True
    r_same = client.post("/api/grievances/submit", headers=_h(tok["c1"], {"Idempotency-Key": idem}), json=base_payload)
    assert r_same.status_code == 200 and r_same.json()["duplicate_prevented"] is True and r_same.json()["grievance_id"] == gid

    # Same key + different raw_text / category_id / taluka -> 409 Conflict
    assert client.post("/api/grievances/submit", headers=_h(tok["c1"], {"Idempotency-Key": idem}), json={**base_payload, "raw_text": "Different hospital issue"}).status_code == 409
    assert client.post("/api/grievances/submit", headers=_h(tok["c1"], {"Idempotency-Key": idem}), json={**base_payload, "category_id": "C002"}).status_code == 409
    assert client.post("/api/grievances/submit", headers=_h(tok["c1"], {"Idempotency-Key": idem}), json={**base_payload, "taluka": "Bhokar"}).status_code == 409

    # Original record preserved untouched
    db = SessionLocal()
    rows = db.query(GrievanceTicket).filter(GrievanceTicket.idempotency_key == idem).all()
    assert len(rows) == 1 and rows[0].raw_text == base_payload["raw_text"]
    db.close()

    # Concurrent duplicate requests produce exactly 1 record
    def _send(_):
        return client.post("/api/grievances/submit", headers=_h(tok["c1"], {"Idempotency-Key": "idem-conc-ext05"}), json=base_payload)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        rs = [f.result() for f in [ex.submit(_send, i) for i in range(4)]]
    assert all(r.status_code in (200, 201) for r in rs)
    assert len({r.json()["grievance_id"] for r in rs}) == 1

    # Role-scoped GET /api/grievances/{gid}
    assert client.get(f"/api/grievances/{gid}", headers=_h(t_sen)).status_code == 200
    assert client.get(f"/api/grievances/{gid}", headers=_h(t_duty)).status_code == 200
    assert client.get(f"/api/grievances/{gid}", headers=_h(t_out)).status_code == 403
    assert client.get(f"/api/grievances/{gid}", headers=_h(tok["c2"])).status_code == 403
    assert client.get(f"/api/grievances/{gid}", headers=_h(tok["c1"])).status_code == 200
