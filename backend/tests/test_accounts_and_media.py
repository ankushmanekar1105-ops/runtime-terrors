"""Acceptance tests for account lifecycle (4 ops / 5 roles) and private image/manual review.

Runs on an isolated temporary SQLite database and private temp storage directory.
Zero live Neon mutations, zero real emails/SMS, zero AI/Gemini image calls.
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import uuid
import zlib
from collections import Counter
from datetime import timedelta
from pathlib import Path

import pytest

# Isolate environment BEFORE importing app modules
_TMP_DIR = tempfile.mkdtemp(prefix="rt_test_")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP_DIR, 'test.db').as_posix()}"
os.environ["PRIVATE_MEDIA_DIR"] = str(Path(_TMP_DIR, "private_media"))
os.environ["GEMINI_API_KEY"] = ""
os.environ["LANGFUSE_PUBLIC_KEY"] = ""
os.environ["LANGFUSE_SECRET_KEY"] = ""
os.environ["BCRYPT_ROUNDS"] = "4"
os.environ["DEFAULT_MOCK_WEBHOOK_URL"] = "simulated://local"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from openapi_spec_validator import validate  # noqa: E402

from app.database import (  # noqa: E402
    Attachment,
    EvidenceReviewHistory,
    GrievanceTicket,
    SessionLocal,
    StaffInvitation,
    StaffInvitationInbox,
    User,
    init_db_and_load_csvs,
    utcnow,
)
from app.main import app  # noqa: E402
from app.manage import bootstrap_admin  # noqa: E402
from app.media_service import MAX_IMAGE_BYTES, scan_and_sanitize_attachment  # noqa: E402
from app.security import compute_totp, generate_totp_secret  # noqa: E402


def _make_png(width: int = 2, height: int = 2, color: tuple[int, int, int] = (20, 120, 200)) -> bytes:
    """Build a minimal valid single-frame PNG in memory with optional tEXt metadata chunk."""
    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + bytes(color) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"tEXt", b"Comment\x00GPS=19.16,77.31")
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def test_no_duplicate_routes_and_valid_openapi():
    pairs = []
    op_ids = []

    def walk(routes, prefix=""):
        for r in routes:
            p = prefix + getattr(r, "path", "")
            if hasattr(r, "routes"):
                walk(r.routes, p)
            elif hasattr(r, "methods"):
                for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                    pairs.append((m, p))
                    if getattr(r, "operation_id", None):
                        op_ids.append(r.operation_id)

    walk(app.routes)
    assert [k for k, v in Counter(pairs).items() if v > 1] == []
    assert [k for k, v in Counter(op_ids).items() if v > 1] == []
    validate(app.openapi())


def test_full_account_lifecycle_and_media_manual_review(monkeypatch):
    # Ensure ZERO Gemini calls ever happen during media/evidence flows
    def forbid_ai(*_args, **_kwargs):
        raise AssertionError("Visual AI / Gemini must NOT be called during image or review flows!")

    import app.agents as agents_mod
    monkeypatch.setattr(agents_mod, "_try_gemini_intake", forbid_ai)

    with TestClient(app) as client:
        # Idempotent re-init adds no duplicate users
        db = SessionLocal()
        before_users = db.query(User).count()
        db.close()
        init_db_and_load_csvs()
        db = SessionLocal()
        assert db.query(User).count() == before_users
        db.close()

        # 1. Bootstrap initial POLICY_ADMIN (one-time only!)
        boot = bootstrap_admin(
            email="poladmin@nanded.gov.in",
            name="District Policy Admin",
            password="StrongAdminPassword!1",
            operator="ops-bootstrap-001",
            district="Nanded",
        )
        admin_totp_secret = boot["mfa_secret"]
        with pytest.raises(RuntimeError):
            bootstrap_admin(
                email="poladmin2@nanded.gov.in",
                name="Duplicate Admin",
                password="StrongAdminPassword!2",
                operator="ops-bootstrap-002",
            )

        # Admin login fails without MFA / wrong MFA; succeeds with valid TOTP
        assert client.post("/api/auth/login", json={"identifier": "poladmin@nanded.gov.in", "secret": "StrongAdminPassword!1"}).status_code == 401
        r = client.post("/api/auth/login", json={
            "identifier": "poladmin@nanded.gov.in",
            "secret": "StrongAdminPassword!1",
            "totp_code": compute_totp(admin_totp_secret),
        })
        assert r.status_code == 200, r.text
        admin_hdr = {"Authorization": f"Bearer {r.json()['access_token']}"}

        # Cannot disable final active POLICY_ADMIN
        r = client.post(f"/api/staff/{boot['user_id']}/disable", json={"reason": "test lockout"}, headers=admin_hdr)
        assert r.status_code == 409

        # 2. Citizen signup rejects role/admin/scope fields (422) and returns generic 202
        bad = client.post("/api/auth/signup", json={
            "name": "Eve",
            "mobile_number": "9111122222",
            "secret": "1234",
            "role": "POLICY_ADMIN",
        })
        assert bad.status_code == 422

        s1 = client.post("/api/auth/signup", json={"name": "Asha Citizen", "mobile_number": "9111122222", "taluka": "Nanded", "secret": "1234"})
        assert s1.status_code == 202
        s2 = client.post("/api/auth/signup", json={"name": "Asha Duplicate", "mobile_number": "9111122222", "taluka": "Nanded", "secret": "1234"})
        assert s2.status_code == 202 and s2.json()["message"] == s1.json()["message"]

        # Unverified citizen login fails generically (401)
        assert client.post("/api/auth/login", json={"identifier": "9111122222", "secret": "1234"}).status_code == 401

        db = SessionLocal()
        cit_inbox = db.query(StaffInvitationInbox).filter(StaffInvitationInbox.recipient_contact == "9111122222").first()
        cit_tok = cit_inbox.token_once
        db.close()
        assert client.post("/api/auth/verify", json={"token": cit_tok}).status_code == 204
        cit_login = client.post("/api/auth/login", json={"identifier": "9111122222", "secret": "1234"})
        assert cit_login.status_code == 200
        cit_hdr = {"Authorization": f"Bearer {cit_login.json()['access_token']}"}

        # Citizen cannot invite staff
        assert client.post("/api/auth/invitations", json={"contact": "x@nanded.gov.in"}, headers={**cit_hdr, "Idempotency-Key": str(uuid.uuid4())}).status_code == 403

        # 3. POLICY_ADMIN -> SENIOR_OFFICER invitation, resend rotates token, pre-activation login fails
        inv_key = str(uuid.uuid4())
        r = client.post("/api/auth/invitations", json={"contact": "senior@nanded.gov.in"}, headers={**admin_hdr, "Idempotency-Key": inv_key})
        assert r.status_code == 201, r.text
        senior_inv_id = r.json()["invitation_id"]
        assert "token" not in r.json()
        # Idempotent retry returns same invitation
        r_retry = client.post("/api/auth/invitations", json={"contact": "senior@nanded.gov.in"}, headers={**admin_hdr, "Idempotency-Key": inv_key})
        assert r_retry.json()["invitation_id"] == senior_inv_id
        # Duplicate pending invite rejected (409)
        assert client.post("/api/auth/invitations", json={"contact": "senior@nanded.gov.in"}, headers={**admin_hdr, "Idempotency-Key": str(uuid.uuid4())}).status_code == 409
        # Self-invite rejected (409)
        assert client.post("/api/auth/invitations", json={"contact": "poladmin@nanded.gov.in"}, headers={**admin_hdr, "Idempotency-Key": str(uuid.uuid4())}).status_code == 409
        # Cross-district rejected (403)
        assert client.post("/api/auth/invitations", json={"contact": "other@parbhani.gov.in", "district": "Parbhani"}, headers={**admin_hdr, "Idempotency-Key": str(uuid.uuid4())}).status_code == 403

        # Pre-activation login fails
        assert client.post("/api/auth/login", json={"identifier": "senior@nanded.gov.in", "secret": "SeniorStrong!1"}).status_code == 401

        db = SessionLocal()
        old_senior_tok = db.query(StaffInvitationInbox).filter(StaffInvitationInbox.reference_id == senior_inv_id).first().token_once
        db.close()

        # Resend rotates token -> old token rejected
        assert client.post(f"/api/staff/invitations/{senior_inv_id}/resend", headers=admin_hdr).status_code == 200
        db = SessionLocal()
        new_senior_tok = (
            db.query(StaffInvitationInbox)
            .filter(StaffInvitationInbox.reference_id == senior_inv_id)
            .order_by(StaffInvitationInbox.id.desc())
            .first()
            .token_once
        )
        db.close()
        assert new_senior_tok != old_senior_tok

        senior_mfa = generate_totp_secret()
        assert client.post("/api/auth/invitations/accept", json={
            "token": old_senior_tok, "name": "Senior Officer", "password": "SeniorStrong!1",
            "mfa_secret": senior_mfa, "totp_code": compute_totp(senior_mfa),
        }).status_code == 400
        assert client.post("/api/auth/invitations/accept", json={
            "token": new_senior_tok, "name": "Senior Officer", "password": "SeniorStrong!1",
            "mfa_secret": senior_mfa, "totp_code": compute_totp(senior_mfa),
        }).status_code == 204
        # Reused token fails generically
        assert client.post("/api/auth/invitations/accept", json={
            "token": new_senior_tok, "name": "Senior Officer", "password": "SeniorStrong!1",
            "mfa_secret": senior_mfa, "totp_code": compute_totp(senior_mfa),
        }).status_code == 400

        senior_login = client.post("/api/auth/login", json={
            "identifier": "senior@nanded.gov.in", "secret": "SeniorStrong!1", "totp_code": compute_totp(senior_mfa),
        })
        assert senior_login.status_code == 200 and senior_login.json()["role"] == "SENIOR_OFFICER"
        senior_hdr = {"Authorization": f"Bearer {senior_login.json()['access_token']}"}

        # 4. SENIOR -> SUPERVISOR (D001, Nanded) -> DUTY_OFFICER (D001, Nanded)
        r = client.post("/api/auth/invitations", json={
            "contact": "sup.pwd@nanded.gov.in", "department_id": "D001", "taluka": "Nanded",
        }, headers={**senior_hdr, "Idempotency-Key": str(uuid.uuid4())})
        assert r.status_code == 201 and r.json()["target_role"] == "SUPERVISOR"
        sup_inv_id = r.json()["invitation_id"]
        db = SessionLocal()
        sup_tok = db.query(StaffInvitationInbox).filter(StaffInvitationInbox.reference_id == sup_inv_id).first().token_once
        db.close()
        sup_mfa = generate_totp_secret()
        assert client.post("/api/auth/invitations/accept", json={
            "token": sup_tok, "name": "PWD Supervisor", "password": "SupervisorStrong!1",
            "mfa_secret": sup_mfa, "totp_code": compute_totp(sup_mfa),
        }).status_code == 204
        sup_hdr = {"Authorization": f"Bearer {client.post('/api/auth/login', json={'identifier': 'sup.pwd@nanded.gov.in', 'secret': 'SupervisorStrong!1', 'totp_code': compute_totp(sup_mfa)}).json()['access_token']}"}

        # Cross-scope supervisor invite rejected
        assert client.post("/api/auth/invitations", json={
            "contact": "bad.duty@nanded.gov.in", "department_id": "D002", "taluka": "Nanded",
        }, headers={**sup_hdr, "Idempotency-Key": str(uuid.uuid4())}).status_code == 403

        r = client.post("/api/auth/invitations", json={
            "contact": "duty.pwd@nanded.gov.in",
        }, headers={**sup_hdr, "Idempotency-Key": str(uuid.uuid4())})
        assert r.status_code == 201 and r.json()["target_role"] == "DUTY_OFFICER"
        duty_inv_id = r.json()["invitation_id"]
        db = SessionLocal()
        duty_tok = db.query(StaffInvitationInbox).filter(StaffInvitationInbox.reference_id == duty_inv_id).first().token_once
        db.close()
        duty_mfa = generate_totp_secret()
        assert client.post("/api/auth/invitations/accept", json={
            "token": duty_tok, "name": "PWD Duty Officer", "password": "DutyStrong!123",
            "mfa_secret": duty_mfa, "totp_code": compute_totp(duty_mfa),
        }).status_code == 204
        duty_login = client.post("/api/auth/login", json={
            "identifier": "duty.pwd@nanded.gov.in", "secret": "DutyStrong!123", "totp_code": compute_totp(duty_mfa),
        })
        assert duty_login.status_code == 200
        duty_hdr = {"Authorization": f"Bearer {duty_login.json()['access_token']}"}

        # Duty officer cannot invite
        assert client.post("/api/auth/invitations", json={"contact": "nope@nanded.gov.in"}, headers={**duty_hdr, "Idempotency-Key": str(uuid.uuid4())}).status_code == 403

        # 5. Draft -> upload citizen ISSUE image -> forged/oversize rejected -> scan -> submit -> retry idempotent
        drf = client.post("/api/grievances/drafts", json={"raw_text": "Large pothole near Clock Tower", "category_id": "C001", "taluka": "Nanded", "locality": "Clock Tower"}, headers=cit_hdr)
        assert drf.status_code == 201
        draft_id = drf.json()["draft_id"]

        # Forged SVG & EXE rejected (415); oversize rejected (413)
        assert client.post(f"/api/grievances/drafts/{draft_id}/images", files={"file": ("bad.png", b"<svg></svg>", "image/png")}, headers={**cit_hdr, "Idempotency-Key": str(uuid.uuid4())}).status_code == 415
        assert client.post(f"/api/grievances/drafts/{draft_id}/images", files={"file": ("bad.jpg", b"MZ\x90\x00exe", "image/jpeg")}, headers={**cit_hdr, "Idempotency-Key": str(uuid.uuid4())}).status_code == 415
        assert client.post(f"/api/grievances/drafts/{draft_id}/images", files={"file": ("big.png", b"\x89PNG" + b"x" * (MAX_IMAGE_BYTES + 10), "image/png")}, headers={**cit_hdr, "Idempotency-Key": str(uuid.uuid4())}).status_code == 413

        png_issue = _make_png(4, 4, (200, 30, 30))
        img_key = str(uuid.uuid4())
        up = client.post(f"/api/grievances/drafts/{draft_id}/images", files={"file": ("pothole.png", png_issue, "image/png")}, headers={**cit_hdr, "Idempotency-Key": img_key})
        assert up.status_code == 202 and up.json()["scan_status"] == "QUARANTINED" and up.json()["purpose"] == "ISSUE"
        issue_att_id = up.json()["attachment_id"]
        # Idempotent retry returns same attachment_id
        assert client.post(f"/api/grievances/drafts/{draft_id}/images", files={"file": ("pothole.png", png_issue, "image/png")}, headers={**cit_hdr, "Idempotency-Key": img_key}).json()["attachment_id"] == issue_att_id
        # Pending scan preview is inaccessible (409)
        assert client.get(f"/api/attachments/{issue_att_id}/content", headers=cit_hdr).status_code == 409

        # Submit draft (retry returns exact same grievance_id)
        submit_body = {
            "raw_text": "Large pothole near Clock Tower",
            "category_id": "C001",
            "department": "Public Works Department",
            "taluka": "Nanded",
            "summary": "Pothole near Clock Tower",
            "priority": "HIGH",
            "estimated_sla_hours": 48,
            "locality": "Clock Tower",
            "draft_id": draft_id,
        }
        sub1 = client.post("/api/grievances/submit", json=submit_body, headers=cit_hdr)
        assert sub1.status_code == 201
        gid = sub1.json()["grievance_id"]
        sub2 = client.post("/api/grievances/submit", json=submit_body, headers=cit_hdr)
        assert sub2.json()["grievance_id"] == gid

        # Draft attachment moved atomically onto grievance
        db = SessionLocal()
        att_row = db.query(Attachment).filter(Attachment.attachment_id == issue_att_id).first()
        assert att_row.draft_id is None and att_row.grievance_id == gid
        db.close()

        # Scan issue image -> metadata stripped -> preview accessible ONLY to authorized users
        db = SessionLocal()
        assert scan_and_sanitize_attachment(db, issue_att_id)["scan_status"] == "CLEAN"
        db.close()
        prev_res = client.get(f"/api/attachments/{issue_att_id}/content", headers=cit_hdr)
        assert prev_res.status_code == 200 and b"tEXt" not in prev_res.content and b"GPS=" not in prev_res.content
        assert client.get(f"/api/attachments/{issue_att_id}/content", headers=admin_hdr).status_code == 404  # POLICY_ADMIN denied!

        # 6. Citizen cannot claim AFTER; Duty officer uploads AFTER (ticket stays OPEN!)
        cur_rev = lambda: SessionLocal().query(GrievanceTicket).filter(GrievanceTicket.grievance_id == gid).first().rev
        assert client.post(f"/api/grievances/{gid}/images", files={"file": ("a.png", _make_png(4, 4, (1, 2, 3)), "image/png")}, data={"purpose": "AFTER", "rev": str(cur_rev())}, headers={**cit_hdr, "Idempotency-Key": str(uuid.uuid4())}).status_code == 403

        png_after = _make_png(4, 4, (30, 180, 30))
        after_up = client.post(f"/api/grievances/{gid}/images", files={"file": ("after.png", png_after, "image/png")}, data={"purpose": "AFTER", "rev": str(cur_rev()), "task_id": "TASK-1", "landmark_confirmed": "true"}, headers={**duty_hdr, "Idempotency-Key": str(uuid.uuid4())})
        assert after_up.status_code == 202
        after_att_id = after_up.json()["attachment_id"]
        # Photo upload alone never resolves case!
        db = SessionLocal()
        assert db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == gid).first().status != "RESOLVED"
        # Linking unscanned AFTER fails (409)
        db.close()
        assert client.post(f"/api/officer/tickets/{gid}/evidence", json={"rev": cur_rev(), "baseline_attachment_id": issue_att_id, "after_attachment_id": after_att_id, "task_id": "TASK-1", "work_note": "Filled pothole", "landmark_confirmed": True}, headers=duty_hdr).status_code == 409

        db = SessionLocal()
        assert scan_and_sanitize_attachment(db, after_att_id)["scan_status"] == "CLEAN"
        db.close()

        # Wrong task rejected (409); identical baseline/after rejected (422)
        assert client.post(f"/api/officer/tickets/{gid}/evidence", json={"rev": cur_rev(), "baseline_attachment_id": issue_att_id, "after_attachment_id": after_att_id, "task_id": "WRONG-TASK", "work_note": "x", "landmark_confirmed": True}, headers=duty_hdr).status_code == 409
        assert client.post(f"/api/officer/tickets/{gid}/evidence", json={"rev": cur_rev(), "baseline_attachment_id": issue_att_id, "after_attachment_id": issue_att_id, "task_id": "TASK-1", "work_note": "x", "landmark_confirmed": True}, headers=duty_hdr).status_code == 422

        # Valid link: citizen ISSUE baseline + officer AFTER -> PENDING with ai_assessment_status=NOT_RUN!
        ev_res = client.post(f"/api/officer/tickets/{gid}/evidence", json={"rev": cur_rev(), "baseline_attachment_id": issue_att_id, "after_attachment_id": after_att_id, "task_id": "TASK-1", "work_note": "Hot-mix patch completed", "landmark_confirmed": True}, headers=duty_hdr)
        assert ev_res.status_code == 201, ev_res.text
        ev_id = ev_res.json()["evidence_id"]
        assert ev_res.json()["review_decision"] == "PENDING"
        assert ev_res.json()["ai_assessment_status"] == "NOT_RUN"
        assert "MISSING_GPS_HUMAN_CHECK" in ev_res.json()["uncertainty_flags"]

        # Cannot resolve before approval (409); self-review blocked (403)
        assert client.patch(f"/api/officer/tickets/{gid}", json={"status": "RESOLVED", "resolution_notes": "Premature"}, headers=duty_hdr).status_code == 409
        assert client.patch(f"/api/officer/evidence/{ev_id}/review", json={"decision": "APPROVED", "reason": "self"}, headers=duty_hdr).status_code == 403

        # Supervisor records NEEDS_MORE_EVIDENCE then APPROVED; both preserved in history!
        assert client.patch(f"/api/officer/evidence/{ev_id}/review", json={"decision": "NEEDS_MORE_EVIDENCE", "reason": "Clarify curb edge"}, headers=sup_hdr).status_code == 200
        assert client.patch(f"/api/officer/evidence/{ev_id}/review", json={"decision": "APPROVED", "reason": "Verified manually"}, headers=sup_hdr).status_code == 200
        db = SessionLocal()
        hist = db.query(EvidenceReviewHistory).filter(EvidenceReviewHistory.evidence_id == ev_id).all()
        assert [h.decision for h in hist] == ["NEEDS_MORE_EVIDENCE", "APPROVED"]
        db.close()

        # Now resolve succeeds!
        assert client.patch(f"/api/officer/tickets/{gid}", json={"status": "RESOLVED", "resolution_notes": "Patch verified and closed."}, headers=duty_hdr).status_code == 200

        # Dispute increments repair_cycle; stale cycle review blocked (409)
        assert client.post(f"/api/grievances/{gid}/dispute", json={"reason": "Patch cracked again"}, headers=cit_hdr).status_code == 200
        assert client.patch(f"/api/officer/evidence/{ev_id}/review", json={"decision": "REJECTED", "reason": "stale"}, headers=sup_hdr).status_code == 409

        # 7. Disabling manager revokes their sessions + pending invites while preserving subordinate login!
        r_pend = client.post("/api/auth/invitations", json={"contact": "pending.duty@nanded.gov.in"}, headers={**sup_hdr, "Idempotency-Key": str(uuid.uuid4())})
        assert r_pend.status_code == 201
        pend_id = r_pend.json()["invitation_id"]

        db = SessionLocal()
        sup_uid = db.query(User).filter(User.email == "sup.pwd@nanded.gov.in").first().id
        db.close()
        dis = client.post(f"/api/staff/{sup_uid}/disable", json={"reason": "Transferred out"}, headers=senior_hdr)
        assert dis.status_code == 200 and dis.json()["revoked_invitations"] == 1
        # Old supervisor JWT immediately invalidated via session_version!
        assert client.get("/api/officer/tickets", headers=sup_hdr).status_code == 401
        # Subordinate DUTY_OFFICER can STILL operate independently!
        assert client.get("/api/officer/tickets", headers=duty_hdr).status_code == 200
        db = SessionLocal()
        assert db.query(StaffInvitation).filter(StaffInvitation.invitation_id == pend_id).first().status == "REVOKED"
        db.close()
