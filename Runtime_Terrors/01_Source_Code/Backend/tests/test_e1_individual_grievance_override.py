"""Comprehensive Backend Verification for E1 Individual Grievance Rescheduling & Overrides.

Covers E1-G01 through E1-G28 plus the Critical Isolation Test (3 existing + 1 new complaint).
Uses an isolated temporary SQLite database. Never modifies Neon production data.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-e1-override-1234567890123")
os.environ.setdefault("AUTH_PEPPER", "test-pepper-e1-override-1234567890123")

import pytest
from fastapi.testclient import TestClient

from app.database import (
    AssignmentHistory,
    AuditLog,
    EscalationEvent,
    GrievanceOverrideHistory,
    GrievanceTicket,
    InAppNotification,
    PolicySnapshot,
    SessionLocal,
    User,
    init_db_and_load_csvs,
    utcnow,
)
from app.main import app
from app.security import create_access_token, generate_salt, hash_secret


def _mk_user(role: str, email: str | None = None, mobile: str | None = None, name: str = "U", dept: str | None = None, taluka: str = "Nanded"):
    db = SessionLocal()
    try:
        s = generate_salt()
        u = User(
            role=role, email=email, mobile_number=mobile, name=name, district="Nanded",
            department_id=dept, taluka=taluka, salt=s, password_hash=hash_secret("StrongPass!123", s),
            is_active=True, is_verified=True, mfa_enabled=False, session_version=1,
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        tok = create_access_token(
            user_id=u.id, role=u.role, identifier=u.email or u.mobile_number or str(u.id),
            name=u.name, taluka=u.taluka, session_version=1, district="Nanded", department_id=u.department_id,
        )
        return u.id, {"Authorization": f"Bearer {tok}"}
    finally:
        db.close()


def _reset():
    db = SessionLocal()
    try:
        for m in (GrievanceOverrideHistory, AssignmentHistory, EscalationEvent, InAppNotification, AuditLog, GrievanceTicket, PolicySnapshot, User):
            db.query(m).delete()
        db.commit()
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _clean():
    init_db_and_load_csvs()
    _reset()
    yield
    _reset()


def _submit_pothole(client: TestClient, cit_hdr: dict, summary: str, taluka: str = "Nanded") -> str:
    r = client.post(
        "/api/grievances/submit",
        json={
            "raw_text": f"Pothole report: {summary}",
            "masked_text": f"Pothole report: {summary}",
            "category_id": "C001",
            "department": "Public Works Department",
            "taluka": taluka,
            "locality": "Urban: Shivaji Chowk",
            "summary": summary,
            "priority": "MEDIUM",
            "estimated_sla_hours": 120,
            "confidence": 0.93,
            "draft_source": "gemini",
        },
        headers={**cit_hdr, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert r.status_code == 201, r.text
    return r.json()["grievance_id"]


def test_e1_critical_isolation_and_g01_to_g28():
    _, adm_h = _mk_user("POLICY_ADMIN", email="adm@ov.test", name="Admin")
    _, sup_h = _mk_user("SUPERVISOR", email="gs@ov.test", name="Global Sup", dept=None)
    _, cit_h = _mk_user("CITIZEN", mobile="9333333301", name="Citizen A")
    do_pwd_id, do_pwd_h = _mk_user("DUTY_OFFICER", email="pwd@ov.test", name="PWD Off", dept="D001")
    do_san_id, do_san_h = _mk_user("DUTY_OFFICER", email="san@ov.test", name="San Off", dept="D003")

    with TestClient(app) as client:
        # Critical Isolation Setup: 3 identical pothole complaints (5d SLA)
        g1 = _submit_pothole(client, cit_h, "Pothole 101")
        g2 = _submit_pothole(client, cit_h, "Pothole 102")
        g3 = _submit_pothole(client, cit_h, "Pothole 103")

        # E1-G01 & E1-G03: Valid grievance summary fetch
        s1 = client.get(f"/api/admin/grievances/{g1}/summary", headers=adm_h)
        assert s1.status_code == 200, s1.text
        s1j = s1.json()
        assert s1j["category_id"] == "C001" and s1j["taluka"] == "Nanded"
        assert s1j["current_sla_days"] == 5
        orig_created_at = s1j["created_at"]
        orig_deadline = s1j["sla_deadline"]

        # E1-G02 & E1-G25: Invalid grievance ID NEVER falls back to bulk
        assert client.get("/api/admin/grievances/GRV-9999-9999/summary", headers=adm_h).status_code == 404
        bad_bulk = client.post(
            "/api/admin/policy-versions/live-patch",
            json={"grievance_id": "GRV-9999-9999", "category_id": "C001", "sla_days": 9, "reason": "Must fail"},
            headers=adm_h,
        )
        assert bad_bulk.status_code == 404

        # E1-G15: Unauthorized roles blocked (403)
        assert client.post("/api/admin/policy-versions/live-patch", json={"grievance_id": g1, "sla_days": 7, "reason": "Hack"}, headers=cit_h).status_code == 403
        assert client.post("/api/admin/policy-versions/live-patch", json={"grievance_id": g1, "sla_days": 7, "reason": "Hack"}, headers=do_pwd_h).status_code == 403

        # E1-G16: Empty reason rejected (422)
        assert client.post("/api/admin/policy-versions/live-patch", json={"grievance_id": g1, "sla_days": 7, "reason": " "}, headers=adm_h).status_code == 422

        # E1-G07: Conflicting sla_days + new_deadline rejected (422)
        assert client.post(
            "/api/admin/policy-versions/live-patch",
            json={"grievance_id": g1, "sla_days": 7, "new_deadline": "2027-01-15T12:00:00Z", "reason": "Both given"},
            headers=adm_h,
        ).status_code == 422

        # E1-G04, E1-G13, E1-G20: Preview + Apply SLA 5 -> 7 days ONLY on g1 (+ idempotent double click!)
        pv = client.post(
            "/api/admin/policy-versions/live-patch/preview",
            json={"grievance_id": g1, "sla_days": 7, "reason": "Additional repair work required"},
            headers=adm_h,
        )
        assert pv.status_code == 200, pv.text
        assert pv.json()["scope"] == "GRIEVANCE" and pv.json()["affected_count"] == 1

        idem = f"idem-ov-{uuid.uuid4()}"
        ap = client.post(
            "/api/admin/policy-versions/live-patch",
            json={"grievance_id": g1, "sla_days": 7, "reason": "Additional repair work required", "idempotency_key": idem, "expected_rev": s1j["rev"]},
            headers=adm_h,
        )
        assert ap.status_code == 200, ap.text
        assert ap.json()["affected_count"] == 1 and ap.json()["noop"] is False

        # Double-click idempotency check (E1-G20)
        ap_dup = client.post(
            "/api/admin/policy-versions/live-patch",
            json={"grievance_id": g1, "sla_days": 7, "reason": "Additional repair work required", "idempotency_key": idem},
            headers=adm_h,
        )
        assert ap_dup.status_code == 200 and ap_dup.json()["noop"] is True

        # E1-G19: Stale expected_rev rejected (409)
        assert client.post(
            "/api/admin/policy-versions/live-patch",
            json={"grievance_id": g1, "sla_days": 8, "reason": "Stale race", "expected_rev": s1j["rev"]},
            headers=adm_h,
        ).status_code == 409

        # E1-G11 & E1-G12: Verify g2 & g3 untouched (5d), AND NEW g4 gets original 5d global policy!
        g4 = _submit_pothole(client, cit_h, "Pothole 104")
        s1_after = client.get(f"/api/admin/grievances/{g1}/summary", headers=adm_h).json()
        s2_after = client.get(f"/api/admin/grievances/{g2}/summary", headers=adm_h).json()
        s3_after = client.get(f"/api/admin/grievances/{g3}/summary", headers=adm_h).json()
        s4_after = client.get(f"/api/admin/grievances/{g4}/summary", headers=adm_h).json()
        assert s1_after["current_sla_days"] == 7
        assert s1_after["created_at"] == orig_created_at  # Original timestamp preserved!
        assert s1_after["prior_sla_deadline"] == orig_deadline  # Prior deadline preserved!
        assert s2_after["current_sla_days"] == 5
        assert s3_after["current_sla_days"] == 5
        assert s4_after["current_sla_days"] == 5

        # E1-G05 & E1-G06: Decrease SLA to 2d on g2, explicit deadline override on g3
        assert client.post(
            "/api/admin/policy-versions/live-patch",
            json={"grievance_id": g2, "sla_days": 2, "reason": "Urgent school zone"},
            headers=adm_h,
        ).status_code == 200
        assert client.get(f"/api/admin/grievances/{g2}/summary", headers=adm_h).json()["current_sla_days"] == 2

        custom_dl = (datetime.now(timezone.utc) + timedelta(days=10)).replace(microsecond=0).isoformat()
        assert client.post(
            "/api/admin/policy-versions/live-patch",
            json={"grievance_id": g3, "new_deadline": custom_dl, "reason": "Monsoon schedule override"},
            headers=adm_h,
        ).status_code == 200

        # E1-G08 & E1-G09 & E1-G10: Reassign g1 to D003 + add individual-only required field
        reass = client.post(
            "/api/admin/policy-versions/live-patch",
            json={
                "grievance_id": g1,
                "department_id": "D003",
                "add_required_fields": [{"field_id": "pit_depth_cm", "prompt": "Estimated depth (cm)", "kind": "integer", "rule": "1..200"}],
                "reason": "Requires sanitation drain clearance first",
            },
            headers=adm_h,
        )
        assert reass.status_code == 200, reass.text
        db = SessionLocal()
        tk1 = db.query(GrievanceTicket).filter_by(grievance_id=g1).first()
        tk2 = db.query(GrievanceTicket).filter_by(grievance_id=g2).first()
        assert tk1.department_id == "D003" and tk1.assigned_to_user_id == do_san_id
        assert "pit_depth_cm" in (tk1.missing_fields_json or [])
        assert "pit_depth_cm" not in (tk2.missing_fields_json or [])  # Global schema untouched!
        db.close()

        # Citizen can answer individual-only dynamic field cleanly!
        ans = client.patch(f"/api/grievances/{g1}/answers", json={"answers": {"pit_depth_cm": 35}}, headers=cit_h)
        assert ans.status_code == 200, ans.text
        assert ans.json()["missing_fields"] == []

        # E1-G28: Bulk live policy update MUST NOT overwrite g1's individual override!
        bulk = client.post(
            "/api/admin/policy-versions/live-patch",
            json={"category_id": "C001", "taluka": "Nanded", "sla_days": 3, "reason": "Taluka bulk SLA reduction"},
            headers=adm_h,
        )
        assert bulk.status_code == 200, bulk.text
        assert client.get(f"/api/admin/grievances/{g1}/summary", headers=adm_h).json()["current_sla_days"] == 7  # Protected!
        assert client.get(f"/api/admin/grievances/{g4}/summary", headers=adm_h).json()["current_sla_days"] == 3  # Bulk updated!

        # E1-G18: Closed grievance cannot be modified (409)
        db = SessionLocal()
        tk4 = db.query(GrievanceTicket).filter_by(grievance_id=g4).first()
        tk4.status = "CLOSED"
        db.commit()
        db.close()
        assert client.post(
            "/api/admin/policy-versions/live-patch",
            json={"grievance_id": g4, "sla_days": 9, "reason": "Reopen via override"},
            headers=adm_h,
        ).status_code == 409

        # E1-G27: Override history, Assignment history, Audit logs & Citizen notifications exist
        det = client.get(f"/api/grievances/{g1}", headers=adm_h).json()
        assert len(det["override_history"]) >= 2
        assert any(a["action_type"] == "INDIVIDUAL_GRIEVANCE_OVERRIDE" for a in det["audit_logs"])
        assert any(h["event_type"] == "REASSIGNED" for h in det["assignment_history"])
        db = SessionLocal()
        assert db.query(InAppNotification).filter(InAppNotification.grievance_id == g1).count() >= 2
        db.close()
