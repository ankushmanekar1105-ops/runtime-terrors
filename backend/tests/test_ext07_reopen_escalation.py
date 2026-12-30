"""
Extension 07: Reopening & Escalating Missed Deadlines — Comprehensive Tests.

Verifies on an isolated temporary SQLite DB:
1. Citizen dispute reopens on the SAME grievance_id preserving original age (`created_at`),
   evidence, prior SLA deadline (`prior_sla_deadline`), and full `AuditLog` timeline.
2. Single-trigger idempotency on disputes (duplicate reopen / stale `rev` rejected 409).
3. Missed-deadline SLA escalation ladder (`0 DUTY_OFFICER -> 1 SUPERVISOR -> 2 SENIOR_OFFICER
   -> 3 HUMAN_INTERVENTION`) via `/api/system/escalations/run` with simulated clock
   (`simulate_hours_forward`) and zero duplicate escalations on repeated sweeps.
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

_tmp_db = Path(tempfile.mkdtemp(prefix="rt_ext07_"), "ext07.db").as_posix()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db}"
os.environ["GEMINI_API_KEY"] = ""
os.environ["LANGFUSE_PUBLIC_KEY"] = ""
os.environ["LANGFUSE_SECRET_KEY"] = ""
os.environ["BCRYPT_ROUNDS"] = "4"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import (  # noqa: E402
    AuditLog,
    EscalationEvent,
    EvidenceSubmission,
    GrievanceTicket,
    SessionLocal,
    User,
    init_db_and_load_csvs,
)
from app.main import app  # noqa: E402
from app.security import create_access_token, generate_salt, hash_secret  # noqa: E402


def _hdr(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def ext07_env():
    init_db_and_load_csvs()
    db = SessionLocal()
    for email, role, name, taluka, dept in [
        ("cit07@test.local", "CITIZEN", "Citizen 07", "Nanded", None),
        ("duty07@test.local", "DUTY_OFFICER", "Duty 07", "Nanded", "D002"),
        ("sup07@test.local", "SUPERVISOR", "Supervisor 07", "Nanded", "D002"),
        ("sen07@test.local", "SENIOR_OFFICER", "Senior 07", "Nanded", None),
    ]:
        u = db.query(User).filter(User.email == email).first()
        if not u:
            salt = generate_salt()
            u = User(
                name=name,
                email=email,
                mobile_number="9900770001" if role == "CITIZEN" else None,
                salt=salt,
                password_hash=hash_secret("pass1234", salt),
                role=role,
                taluka=taluka,
                district="Nanded",
                department_id=dept,
                is_active=True,
                is_verified=True,
            )
            db.add(u)
            db.flush()
    db.commit()
    cit = db.query(User).filter(User.email == "cit07@test.local").first()
    duty = db.query(User).filter(User.email == "duty07@test.local").first()
    sup = db.query(User).filter(User.email == "sup07@test.local").first()
    sen = db.query(User).filter(User.email == "sen07@test.local").first()
    ctx = {
        "cid": cit.id,
        "tc": create_access_token(cit.id, "CITIZEN", "9900770001", cit.name, "Nanded"),
        "td": create_access_token(duty.id, "DUTY_OFFICER", duty.email, duty.name, "Nanded", department_id="D002"),
        "tsup": create_access_token(sup.id, "SUPERVISOR", sup.email, sup.name, "Nanded", department_id="D002"),
        "tsen": create_access_token(sen.id, "SENIOR_OFFICER", sen.email, sen.name, "Nanded"),
    }
    db.close()
    with TestClient(app) as client:
        yield client, ctx


def test_dispute_reopen_same_id_preserves_history_and_idempotency(ext07_env):
    client, ctx = ext07_env
    orig_ts = datetime(2026, 12, 20, 8, 0, 0)
    orig_due = orig_ts + timedelta(hours=72)
    gid = "GRV-EXT07-REOPEN-01"

    db = SessionLocal()
    tk = GrievanceTicket(
        grievance_id=gid,
        citizen_user_id=ctx["cid"],
        citizen_name="Citizen 07",
        citizen_contact="9900770001",
        raw_text="Water pipe still broken near Clock Tower",
        masked_text="Water pipe still broken near Clock Tower",
        ai_summary="Water pipe broken",
        category_id="C003",
        department_id="D002",
        department="Water Supply Department",
        taluka="Nanded",
        locality="Clock Tower",
        priority="MEDIUM",
        status="RESOLVED",
        sla_deadline=orig_due,
        repair_cycle=1,
        rev=2,
        created_at=orig_ts,
        updated_at=orig_ts,
    )
    ev = EvidenceSubmission(
        evidence_id="EVD-EXT07-1",
        grievance_id=gid,
        submitted_by_user_id=ctx["cid"],
        repair_cycle=1,
        evidence_mode="officer_note",
        work_note="Claimed resolved",
        review_decision="APPROVED",
        ai_assessment_status="NOT_RUN",
    )
    db.add_all([
        tk,
        ev,
        AuditLog(grievance_id=gid, action_type="TICKET_SUBMITTED", actor="CITIZEN_PORTAL", reasoning="Initial filing"),
        AuditLog(grievance_id=gid, action_type="STATUS_UPDATED", actor="HUMAN_OFFICER", reasoning="Marked resolved"),
    ])
    db.commit()
    db.close()

    # Citizen disputes -> reopens on SAME ID, advances escalation 0 -> 1 (SUPERVISOR), preserves age & evidence
    r = client.post(
        f"/api/grievances/{gid}/dispute",
        headers=_hdr(ctx["tc"]),
        json={"reason": "Leak restarted at the exact joint.", "rev": 2},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["grievance_id"] == gid
    assert body["status"] == "HUMAN_REVIEW"
    assert body["repair_cycle"] == 2
    assert body["escalation_level"] == 1
    assert body["escalation_owner_role"] == "SUPERVISOR"
    assert body["prior_sla_deadline"] is not None

    # Single-trigger idempotency: stale rev (409) & repeated reopen (409) do NOT double escalate
    r_stale = client.post(
        f"/api/grievances/{gid}/dispute",
        headers=_hdr(ctx["tc"]),
        json={"reason": "Duplicate click", "rev": 2},
    )
    assert r_stale.status_code == 409
    r_dup = client.post(
        f"/api/grievances/{gid}/dispute",
        headers=_hdr(ctx["tc"]),
        json={"reason": "Second dispute without officer update"},
    )
    assert r_dup.status_code == 409

    det = client.get(f"/api/grievances/{gid}", headers=_hdr(ctx["tc"])).json()
    assert det["grievance_id"] == gid
    assert det["escalation_level"] == 1
    assert [a["action_type"] for a in det["audit_logs"]][:2] == ["TICKET_SUBMITTED", "STATUS_UPDATED"]
    assert any(a["action_type"] == "TICKET_DISPUTED" for a in det["audit_logs"])

    db = SessionLocal()
    assert db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == gid).first().created_at == orig_ts
    assert db.query(EvidenceSubmission).filter(EvidenceSubmission.grievance_id == gid).count() == 1
    assert db.query(EscalationEvent).filter(EscalationEvent.grievance_id == gid).count() == 1
    db.close()


def test_missed_deadline_ladder_with_simulated_clock_and_idempotency(ext07_env):
    client, ctx = ext07_env
    now = datetime.utcnow()
    gid = "GRV-EXT07-LADDER-01"

    db = SessionLocal()
    tk = GrievanceTicket(
        grievance_id=gid,
        citizen_user_id=ctx["cid"],
        citizen_name="Citizen 07",
        citizen_contact="9900770001",
        raw_text="Main pipeline leak near Vazirabad",
        masked_text="Main pipeline leak near Vazirabad",
        ai_summary="Pipeline leak Vazirabad",
        category_id="C003",
        department_id="D002",
        department="Water Supply Department",
        taluka="Nanded",
        locality="Vazirabad",
        priority="MEDIUM",
        status="OPEN",
        sla_deadline=now + timedelta(hours=10),
        escalation_level=0,
        escalation_owner_role="DUTY_OFFICER",
        created_at=now - timedelta(hours=62),
        updated_at=now - timedelta(hours=62),
    )
    db.add(tk)
    db.commit()
    db.close()

    # Step 1: Advance +12h (past 10h initial deadline) -> Level 1 (SUPERVISOR, +24h -> +34h total)
    s1 = client.post("/api/system/escalations/run", headers=_hdr(ctx["td"]), json={"simulate_hours_forward": 12})
    assert s1.status_code == 200 and gid in s1.json()["escalated_tickets"]
    d1 = client.get(f"/api/grievances/{gid}", headers=_hdr(ctx["tsen"])).json()
    assert d1["escalation_level"] == 1
    assert d1["escalation_owner_role"] == "SUPERVISOR"
    assert d1["prior_sla_deadline"] is not None

    # Repeat at exact same simulated +12h -> idempotent NO-OP (stays Level 1)
    s1_dup = client.post("/api/system/escalations/run", headers=_hdr(ctx["td"]), json={"simulate_hours_forward": 12})
    assert s1_dup.status_code == 200 and gid not in s1_dup.json()["escalated_tickets"]

    # Step 2: Advance +36h (past +34h supervisor deadline) -> Level 2 (SENIOR_OFFICER, +12h -> +46h total)
    s2 = client.post("/api/system/escalations/run", headers=_hdr(ctx["tsup"]), json={"simulate_hours_forward": 36})
    assert s2.status_code == 200 and gid in s2.json()["escalated_tickets"]
    d2 = client.get(f"/api/grievances/{gid}", headers=_hdr(ctx["tsen"])).json()
    assert d2["escalation_level"] == 2
    assert d2["escalation_owner_role"] == "SENIOR_OFFICER"

    # Step 3: Advance +48h (past +46h senior deadline) -> Level 3 (HUMAN_INTERVENTION, sla_deadline=None)
    s3 = client.post("/api/system/escalations/run", headers=_hdr(ctx["tsen"]), json={"simulate_hours_forward": 48})
    assert s3.status_code == 200 and gid in s3.json()["escalated_tickets"]
    d3 = client.get(f"/api/grievances/{gid}", headers=_hdr(ctx["tsen"])).json()
    assert d3["escalation_level"] == 3
    assert d3["escalation_owner_role"] == "HUMAN_INTERVENTION"
    assert d3["needs_human_attention"] is True
    assert d3["sla_deadline"] is None

    # Further clock advance never creates a 4th escalation event
    s4 = client.post("/api/system/escalations/run", headers=_hdr(ctx["tsen"]), json={"simulate_hours_forward": 120})
    assert s4.status_code == 200 and gid not in s4.json()["escalated_tickets"]

    db = SessionLocal()
    evs = db.query(EscalationEvent).filter(EscalationEvent.grievance_id == gid).order_by(EscalationEvent.id.asc()).all()
    assert [e.reason_code for e in evs] == ["ESCALATED_SUPERVISOR", "ESCALATED_SENIOR", "HUMAN_INTERVENTION"]
    db.close()
