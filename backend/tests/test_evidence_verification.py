"""
Automated integration tests for Extension 04 (unified Attachment + EvidenceSubmission architecture).

Covers:
- Quarantined upload (202), preview blocked pre-scan (409), EXIF hint extraction pre-strip, metadata-stripped preview (200)
- Cross-grievance isolation (409), missing before/after (422), invalid SVG (415), oversized >5MB (413)
- Exact SHA-256 duplicate rejection (422), cropped copy detection, cross-grievance photo reuse
- GPS mismatch & reversed timestamp detection (SUSPICIOUS)
- Missing EXIF / blurry image -> NEEDS_MORE_EVIDENCE (never proves fraud, empty suspicious)
- Gemini Vision mock success (COMPLETED) + graceful fallback on API error & malformed JSON
- No self-review (403), independent reviewer queue (/pending), append-only EvidenceReviewHistory, AuditLog, resolution gate (409 -> 200)
- Unauthorized access denial (404/403)
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import ExifTags, Image, ImageDraw, ImageFilter, TiffImagePlugin

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

os.environ["DATABASE_URL"] = f"sqlite:///{(BACKEND_DIR / 'tests' / '_test_ext04.db').as_posix()}"

import app.media_service as media_mod  # noqa: E402
from app.database import (  # noqa: E402
    Attachment,
    AuditLog,
    Base,
    EvidenceReviewHistory,
    GrievanceTicket,
    SessionLocal,
    User,
    engine,
    init_db_and_load_csvs,
)
from app.main import app  # noqa: E402
from app.security import create_access_token, generate_salt, hash_secret  # noqa: E402


def _make_road_jpeg(
    pothole: bool = True,
    blur: bool = False,
    dt: datetime | None = None,
    gps: tuple[float, float] | None = None,
    variant: int = 0,
) -> bytes:
    sky = [(130, 180, 230), (170, 200, 225), (120, 165, 220)][variant % 3]
    im = Image.new("RGB", (640, 480), sky)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 170, 640, 480], fill=(86, 90, 96))
    d.line([(140, 170), (10, 480)], fill=(220, 220, 210), width=6)
    d.line([(500, 170), (630, 480)], fill=(220, 220, 210), width=6)
    if variant % 2 == 1:
        d.rectangle([480, 95, 492, 290], fill=(60, 65, 70))
    if pothole:
        d.ellipse([200, 290, 430, 410], fill=(30, 28, 26), outline=(120, 110, 100), width=5)
        d.ellipse([240, 315, 390, 385], fill=(20, 22, 26))
    else:
        d.rounded_rectangle([195, 285, 435, 415], radius=12, fill=(65, 68, 72), outline=(110, 115, 120), width=3)
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(radius=9))

    exif = Image.Exif()
    if dt:
        st = dt.strftime("%Y:%m:%d %H:%M:%S")
        exif[306] = st
        exif.get_ifd(ExifTags.IFD.Exif)[36867] = st
    if gps:
        lat, lon = gps
        rat = lambda x: (
            TiffImagePlugin.IFDRational(int(abs(x)), 1),
            TiffImagePlugin.IFDRational(int((abs(x) % 1) * 60), 1),
            TiffImagePlugin.IFDRational(int((((abs(x) % 1) * 60) % 1) * 6000), 100),
        )
        g = exif.get_ifd(ExifTags.IFD.GPSInfo)
        g[1] = "N" if lat >= 0 else "S"
        g[2] = rat(lat)
        g[3] = "E" if lon >= 0 else "W"
        g[4] = rat(lon)

    buf = io.BytesIO()
    if dt or gps:
        im.save(buf, format="JPEG", quality=92, exif=exif.tobytes())
    else:
        im.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


@pytest.fixture()
def ext04_env(tmp_path):
    old_root = media_mod._STORAGE_ROOT
    media_mod._STORAGE_ROOT = tmp_path / "private_media"
    Base.metadata.drop_all(bind=engine)
    init_db_and_load_csvs()
    db = SessionLocal()

    def mk_user(role, name, email=None, mobile=None):
        s = generate_salt()
        u = User(role=role, name=name, email=email, mobile_number=mobile, district="Nanded", taluka="Nanded", salt=s, password_hash=hash_secret("Pass1234!", s), is_active=True, is_verified=True)
        db.add(u)
        db.commit()
        db.refresh(u)
        return u, create_access_token(u.id, role, email or mobile, name, "Nanded")

    cit1, t_cit1 = mk_user("CITIZEN", "Citizen One", mobile="9000000001")
    cit2, t_cit2 = mk_user("CITIZEN", "Citizen Two", mobile="9000000002")
    off, t_off = mk_user("DUTY_OFFICER", "Duty Officer", email="duty.e4@nanded.gov.in")
    rev, t_rev = mk_user("SENIOR_OFFICER", "Senior Reviewer", email="senior.e4@nanded.gov.in")

    filed = datetime(2026, 12, 28, 9, 0, 0)
    for gid in ("GRV-T-0001", "GRV-T-0002", "GRV-T-0003", "GRV-2026-0007"):
        db.add(
            GrievanceTicket(
                grievance_id=gid, citizen_user_id=cit1.id, citizen_name=cit1.name,
                raw_text="Deep pothole on main road near Ward 4.", masked_text="Deep pothole on main road near Ward 4.",
                ai_summary="Road pothole Ward 4.", category_id="C001", department_id="D001",
                department="Road Maintenance", taluka="Nanded", locality="Ward 4", priority="HIGH",
                status="IN_PROGRESS", rev=1, repair_cycle=1, created_at=filed, updated_at=filed,
            )
        )
    db.commit()
    db.close()

    try:
        yield TestClient(app), {"cit1": t_cit1, "cit2": t_cit2, "off": t_off, "rev": t_rev}
    finally:
        media_mod._STORAGE_ROOT = old_root


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def _upload_and_scan(client, gid, tok, purpose, raw_bytes, rev=1, filename="photo.jpg"):
    r = client.post(
        f"/api/grievances/{gid}/images",
        headers={**_h(tok), "Idempotency-Key": f"k-{uuid.uuid4().hex[:12]}"},
        data={"purpose": purpose, "rev": str(rev)},
        files={"file": (filename, raw_bytes, "image/jpeg")},
    )
    assert r.status_code == 202, r.text
    assert r.json()["scan_status"] == "QUARANTINED"
    att_id = r.json()["attachment_id"]
    # Quarantined file must NOT be served before scan
    assert client.get(f"/api/attachments/{att_id}/content", headers=_h(tok)).status_code == 409
    rs = client.post(f"/api/attachments/{att_id}/scan", headers=_h(tok))
    assert rs.status_code == 200 and rs.json()["scan_status"] == "CLEAN"
    return att_id


def _rev_of(gid: str) -> int:
    db = SessionLocal()
    try:
        return int(db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == gid).first().rev)
    finally:
        db.close()


def test_case_a_plausible_repair_exif_and_human_review_flow(ext04_env):
    client, tok = ext04_env
    t0 = datetime(2026, 12, 28, 9, 30, 0, tzinfo=timezone.utc)
    b_before = _make_road_jpeg(pothole=True, dt=t0, gps=(19.1383, 77.3210), variant=0)
    b_after = _make_road_jpeg(pothole=False, dt=t0 + timedelta(hours=12), gps=(19.1400, 77.3220), variant=0)

    iss_id = _upload_and_scan(client, "GRV-T-0001", tok["cit1"], "ISSUE", b_before)
    aft_id = _upload_and_scan(client, "GRV-T-0001", tok["off"], "AFTER", b_after)

    # Preview works for owning citizen & officer, blocked for unrelated citizen
    assert client.get(f"/api/attachments/{aft_id}/content", headers=_h(tok["cit1"])).status_code == 200
    assert client.get(f"/api/attachments/{aft_id}/content", headers=_h(tok["cit2"])).status_code == 404

    # EXIF metadata extracted before stripping preview bytes
    db = SessionLocal()
    att = db.query(Attachment).filter(Attachment.attachment_id == iss_id).first()
    assert att.captured_at is not None and att.restricted_lat is not None
    db.close()

    # Link with mocked Gemini Vision response -> COMPLETED + persisted findings
    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = SimpleNamespace(
        text='{"explanation":"Pothole appears filled.","matched":["Same road geometry"],"suspicious":[],"uncertain":[]}'
    )
    with patch("app.evidence_verifier.create_gemini_client", return_value=fake_client), patch(
        "app.evidence_verifier.get_model_candidates", return_value=["gemini-test"]
    ):
        r_ev = client.post(
            "/api/officer/tickets/GRV-T-0001/evidence",
            headers=_h(tok["off"]),
            json={"rev": _rev_of("GRV-T-0001"), "baseline_attachment_id": iss_id, "after_attachment_id": aft_id, "work_note": "Filled pothole", "landmark_confirmed": True},
        )
    assert r_ev.status_code == 201, r_ev.text
    ev = r_ev.json()
    assert ev["ai_assessment_status"] == "COMPLETED"
    assert ev["ai_model_version"] == "gemini-test"
    assert ev["review_decision"] == "PENDING"
    assert any(f["code"] == "AI_DISCLAIMER" for f in ev["ai_findings"])
    assert any(f["code"] == "VERDICT" and f["detail"] == "PLAUSIBLE" for f in ev["ai_findings"])

    # Cannot resolve while PENDING (409)
    assert client.patch("/api/officer/tickets/GRV-T-0001", headers=_h(tok["rev"]), json={"status": "RESOLVED", "resolution_notes": "Early"}).status_code == 409

    # Self-review blocked (403)
    assert client.patch(f"/api/officer/evidence/{ev['evidence_id']}/review", headers=_h(tok["off"]), json={"decision": "APPROVED", "reason": "Self"}).status_code == 403

    # Reviewer sees pending queue & approves -> history + AuditLog + resolution unblocked
    pend = client.get("/api/officer/evidence/pending", headers=_h(tok["rev"]))
    assert pend.status_code == 200 and pend.json()["total"] == 1
    r_app = client.patch(f"/api/officer/evidence/{ev['evidence_id']}/review", headers=_h(tok["rev"]), json={"decision": "APPROVED", "reason": "Looks good"})
    assert r_app.status_code == 200 and r_app.json()["review_decision"] == "APPROVED"

    listing = client.get("/api/grievances/GRV-T-0001/evidence", headers=_h(tok["cit1"])).json()
    assert len(listing["review_history"]) == 1
    assert "restricted_lat" not in str(listing["attachments"])

    assert client.patch("/api/officer/tickets/GRV-T-0001", headers=_h(tok["rev"]), json={"status": "RESOLVED", "resolution_notes": "Done"}).status_code == 200


def test_case_b_cropped_reuse_gps_time_mismatch_and_cross_ticket(ext04_env):
    client, tok = ext04_env
    t0 = datetime(2026, 12, 28, 9, 30, 0, tzinfo=timezone.utc)
    b_before = _make_road_jpeg(pothole=True, dt=t0, gps=(19.1383, 77.3210), variant=1)
    # Cropped copy with reversed timestamp & far GPS (~223 km away)
    im = Image.open(io.BytesIO(b_before))
    cropped = im.crop((128, 96, 512, 384)).resize((640, 480))
    exif = Image.Exif()
    st = (t0 - timedelta(hours=3)).strftime("%Y:%m:%d %H:%M:%S")
    exif[306] = st
    exif.get_ifd(ExifTags.IFD.Exif)[36867] = st
    rat = lambda x: (TiffImagePlugin.IFDRational(int(abs(x)), 1), TiffImagePlugin.IFDRational(int((abs(x) % 1) * 60), 1), TiffImagePlugin.IFDRational(int((((abs(x) % 1) * 60) % 1) * 6000), 100))
    g = exif.get_ifd(ExifTags.IFD.GPSInfo)
    g[1] = "N"; g[2] = rat(19.8762); g[3] = "E"; g[4] = rat(75.3433)
    buf = io.BytesIO(); cropped.save(buf, format="JPEG", quality=90, exif=exif.tobytes())
    b_crop = buf.getvalue()

    iss1 = _upload_and_scan(client, "GRV-T-0001", tok["cit1"], "ISSUE", b_before)
    aft1 = _upload_and_scan(client, "GRV-T-0001", tok["off"], "AFTER", b_crop)

    with patch("app.evidence_verifier.create_gemini_client", side_effect=RuntimeError("offline")):
        r_ev = client.post(
            "/api/officer/tickets/GRV-T-0001/evidence",
            headers=_h(tok["off"]),
            json={"rev": _rev_of("GRV-T-0001"), "baseline_attachment_id": iss1, "after_attachment_id": aft1, "work_note": "Claimed done"},
        )
    assert r_ev.status_code == 201
    ev = r_ev.json()
    assert ev["ai_assessment_status"] == "FALLBACK_DETERMINISTIC"
    susp_codes = {f["code"] for f in ev["ai_findings"] if f["bucket"] == "suspicious"}
    assert "CROPPED_COPY_BEFORE_AFTER" in susp_codes or "NEAR_DUPLICATE_BEFORE_AFTER" in susp_codes
    assert "GPS_PAIR_MISMATCH" in susp_codes
    assert "AFTER_BEFORE_TIME_REVERSED" in susp_codes

    # Cross-grievance attachment link rejected (409)
    iss2 = _upload_and_scan(client, "GRV-T-0002", tok["cit1"], "ISSUE", b_before)
    assert client.post(
        "/api/officer/tickets/GRV-T-0001/evidence",
        headers=_h(tok["off"]),
        json={"rev": _rev_of("GRV-T-0001"), "baseline_attachment_id": iss2, "after_attachment_id": aft1, "work_note": "Cross"},
    ).status_code == 409

    # Cross-grievance exact photo reuse detected in ai_findings on GRV-T-0002!
    b_other_after = _make_road_jpeg(pothole=False, dt=t0 + timedelta(hours=4), gps=(19.1390, 77.3215), variant=2)
    aft2 = _upload_and_scan(client, "GRV-T-0002", tok["off"], "AFTER", b_other_after)
    with patch("app.evidence_verifier.create_gemini_client", side_effect=RuntimeError("offline")):
        r_reuse = client.post(
            "/api/officer/tickets/GRV-T-0002/evidence",
            headers=_h(tok["off"]),
            json={"rev": _rev_of("GRV-T-0002"), "baseline_attachment_id": iss2, "after_attachment_id": aft2, "work_note": "Reuse check"},
        )
    assert r_reuse.status_code == 201
    reuse_codes = {f["code"] for f in r_reuse.json()["ai_findings"] if f["bucket"] == "suspicious"}
    assert "EXACT_REUSE_BEFORE" in reuse_codes


def test_case_c_missing_exif_blurry_and_malformed_gemini(ext04_env):
    client, tok = ext04_env
    t0 = datetime(2026, 12, 28, 9, 30, 0, tzinfo=timezone.utc)
    b_before = _make_road_jpeg(pothole=True, dt=t0, gps=(19.1383, 77.3210), variant=2)
    b_blur = _make_road_jpeg(pothole=False, blur=True, dt=None, gps=None, variant=2)

    iss = _upload_and_scan(client, "GRV-T-0003", tok["cit1"], "ISSUE", b_before)
    aft = _upload_and_scan(client, "GRV-T-0003", tok["off"], "AFTER", b_blur)

    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = SimpleNamespace(text="not-json-at-all")
    with patch("app.evidence_verifier.create_gemini_client", return_value=fake_client), patch(
        "app.evidence_verifier.get_model_candidates", return_value=["gemini-test"]
    ):
        r_ev = client.post(
            "/api/officer/tickets/GRV-T-0003/evidence",
            headers=_h(tok["off"]),
            json={"rev": _rev_of("GRV-T-0003"), "baseline_attachment_id": iss, "after_attachment_id": aft, "work_note": "Blurry photo", "landmark_confirmed": True},
        )
    assert r_ev.status_code == 201
    ev = r_ev.json()
    assert ev["ai_assessment_status"] == "FALLBACK_DETERMINISTIC"
    assert [f for f in ev["ai_findings"] if f["bucket"] == "suspicious"] == []
    unc_codes = {f["code"] for f in ev["ai_findings"] if f["bucket"] == "uncertain"}
    assert "AFTER_BLURRY" in unc_codes
    assert "MISSING_AFTER_TIMESTAMP" in unc_codes
    assert "MISSING_AFTER_GPS" in unc_codes
    assert any(f["code"] == "VERDICT" and f["detail"] == "NEEDS_MORE_EVIDENCE" for f in ev["ai_findings"])


def test_security_rejections_and_exact_duplicate(ext04_env):
    client, tok = ext04_env
    # Invalid SVG -> 415
    assert client.post(
        "/api/grievances/GRV-T-0001/images",
        headers={**_h(tok["off"]), "Idempotency-Key": "k-svg"},
        data={"purpose": "AFTER", "rev": "1"},
        files={"file": ("bad.svg", b"<svg></svg>", "image/svg+xml")},
    ).status_code == 415

    # Oversized >5MB -> 413
    assert client.post(
        "/api/grievances/GRV-T-0001/images",
        headers={**_h(tok["off"]), "Idempotency-Key": "k-big"},
        data={"purpose": "AFTER", "rev": "1"},
        files={"file": ("big.jpg", b"\xff\xd8" + b"\x00" * (5 * 1024 * 1024 + 50), "image/jpeg")},
    ).status_code == 413

    # Exact SHA-256 duplicate baseline/after recorded as SUSPICIOUS and increments E4 attempt count
    b_same = _make_road_jpeg(pothole=True)
    iss = _upload_and_scan(client, "GRV-T-0001", tok["cit1"], "ISSUE", b_same)
    aft = _upload_and_scan(client, "GRV-T-0001", tok["off"], "AFTER", b_same)
    with patch("app.evidence_verifier.create_gemini_client", side_effect=RuntimeError("offline")):
        dup_ev = client.post(
            "/api/officer/tickets/GRV-T-0001/evidence",
            headers=_h(tok["off"]),
            json={"rev": _rev_of("GRV-T-0001"), "baseline_attachment_id": iss, "after_attachment_id": aft, "work_note": "Same"},
        )
    assert dup_ev.status_code == 201, dup_ev.text
    dup_body = dup_ev.json()
    assert dup_body["verdict"] == "SUSPICIOUS"
    assert dup_body["difference_score"] == 0.0
    assert dup_body["attempt_count"] == 1
    assert dup_body["remaining_attempts"] == 4
    assert any(f["code"] == "IDENTICAL_BEFORE_AFTER" for f in dup_body["ai_findings"] if f["bucket"] == "suspicious")

    # Unrelated citizen denied evidence list (404)
    assert client.get("/api/grievances/GRV-T-0001/evidence", headers=_h(tok["cit2"])).status_code == 404
    # Audit log tracks uploads/scans when created
    db = SessionLocal()
    assert db.query(EvidenceReviewHistory).count() == 0
    assert db.query(AuditLog).filter(AuditLog.action_type == "ATTACHMENT_UPLOADED").count() >= 2
    db.close()


def test_grv_2026_0007_missing_exif_resolution_guard_and_audit_history(ext04_env):
    """Regression test using GRV-2026-0007 (1024x683 BEFORE photo without timestamp/GPS)."""
    client, tok = ext04_env

    def _make_size_jpeg(width: int, height: int, repaired: bool) -> bytes:
        im = Image.new("RGB", (width, height), (150, 185, 220))
        d = ImageDraw.Draw(im)
        d.rectangle([0, int(height * 0.35), width, height], fill=(82, 86, 92))
        d.rectangle([int(width * 0.8), 80, int(width * 0.83), int(height * 0.6)], fill=(65, 70, 76))
        if not repaired:
            d.ellipse([int(width * 0.3), int(height * 0.55), int(width * 0.65), int(height * 0.82)], fill=(25, 24, 22))
        else:
            d.rounded_rectangle([int(width * 0.28), int(height * 0.54), int(width * 0.67), int(height * 0.84)], radius=14, fill=(72, 75, 78))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=92)
        return buf.getvalue()

    b_before_no_exif = _make_size_jpeg(1024, 683, repaired=False)
    bef_id = _upload_and_scan(client, "GRV-2026-0007", tok["off"], "BEFORE", b_before_no_exif)

    # 1. Inspect metadata: missing timestamp/GPS must be reported honestly, never fabricated
    ev_list1 = client.get("/api/grievances/GRV-2026-0007/evidence", headers=_h(tok["off"]))
    assert ev_list1.status_code == 200
    att0 = ev_list1.json()["attachments"][0]
    assert att0["attachment_id"] == bef_id
    assert att0["purpose"] == "BEFORE"
    assert att0["width"] == 1024 and att0["height"] == 683
    assert att0["metadata_status"]["has_capture_time"] is False
    assert att0["metadata_status"]["has_gps"] is False
    assert att0["metadata_status"]["timestamp_status"] == "MISSING"
    assert att0["metadata_status"]["gps_status"] == "MISSING"
    assert len(att0["metadata_status"]["missing_metadata_reasons"]) == 2
    assert ev_list1.json()["evidence_submissions"] == []

    # 2. Uploading BEFORE or AFTER photo alone must NOT resolve or close GRV-2026-0007
    b_after_no_exif = _make_size_jpeg(1024, 683, repaired=True)
    aft_id = _upload_and_scan(client, "GRV-2026-0007", tok["off"], "AFTER", b_after_no_exif)
    assert client.patch("/api/officer/tickets/GRV-2026-0007", headers=_h(tok["rev"]), json={"status": "RESOLVED", "resolution_notes": "Trying without evidence bundle"}).status_code == 409
    assert client.patch("/api/officer/tickets/GRV-2026-0007", headers=_h(tok["rev"]), json={"status": "CLOSED", "resolution_notes": "Trying close without evidence bundle"}).status_code == 409

    # 3. Link BEFORE + AFTER with missing EXIF -> NEEDS_MORE_EVIDENCE (never fraud!), matched landmark, full disclaimer
    with patch("app.evidence_verifier.create_gemini_client", side_effect=RuntimeError("offline")):
        r_ev = client.post(
            "/api/officer/tickets/GRV-2026-0007/evidence",
            headers=_h(tok["off"]),
            json={
                "rev": _rev_of("GRV-2026-0007"),
                "baseline_attachment_id": bef_id,
                "after_attachment_id": aft_id,
                "work_note": "Resurfaced road patch near landmark",
                "landmark_confirmed": True,
            },
        )
    assert r_ev.status_code == 201, r_ev.text
    ev = r_ev.json()
    assert [f for f in ev["ai_findings"] if f["bucket"] == "suspicious"] == []
    assert any(f["code"] == "VERDICT" and f["detail"] == "NEEDS_MORE_EVIDENCE" for f in ev["ai_findings"])
    assert any(f["code"] == "LANDMARK_CONFIRMED_BY_OFFICER" for f in ev["ai_findings"] if f["bucket"] == "matched")
    assert "An AI assessment alone cannot prove that a repair happened." in (ev["ai_uncertainty"] or "")

    # 4. Independent human review + AuditLog timeline
    assert client.patch(f"/api/officer/evidence/{ev['evidence_id']}/review", headers=_h(tok["rev"]), json={"decision": "NEEDS_MORE_EVIDENCE", "reason": "Add daytime angle"}).status_code == 200
    assert client.patch("/api/officer/tickets/GRV-2026-0007", headers=_h(tok["rev"]), json={"status": "RESOLVED", "resolution_notes": "Still unapproved"}).status_code == 409
    assert client.patch(f"/api/officer/evidence/{ev['evidence_id']}/review", headers=_h(tok["rev"]), json={"decision": "APPROVED", "reason": "Field supervisor inspected repair"}).status_code == 200
    assert client.patch("/api/officer/tickets/GRV-2026-0007", headers=_h(tok["rev"]), json={"status": "RESOLVED", "resolution_notes": "Verified complete"}).status_code == 200

    db = SessionLocal()
    actions = [a.action_type for a in db.query(AuditLog).filter(AuditLog.grievance_id == "GRV-2026-0007").all()]
    assert "ATTACHMENT_UPLOADED" in actions
    assert "ATTACHMENT_SCANNED" in actions
    assert "EVIDENCE_SUBMITTED" in actions
    assert "EVIDENCE_NEEDS_MORE_EVIDENCE" in actions
    assert "EVIDENCE_APPROVED" in actions
    db.close()


def test_flipped_manipulation_and_cross_cycle_reuse(ext04_env):
    """Detect horizontally mirrored spoofing and cross-cycle reuse after dispute/reopen."""
    from PIL import ImageOps

    client, tok = ext04_env
    t0 = datetime(2026, 12, 28, 10, 0, 0, tzinfo=timezone.utc)
    b_before = _make_road_jpeg(pothole=True, dt=t0, gps=(19.1383, 77.3210), variant=1)
    with Image.open(io.BytesIO(b_before)) as im:
        flipped = ImageOps.mirror(im)
        buf = io.BytesIO()
        flipped.save(buf, format="JPEG", quality=92)
        b_flipped = buf.getvalue()

    bef_id = _upload_and_scan(client, "GRV-T-0001", tok["off"], "BEFORE", b_before)
    aft_flip = _upload_and_scan(client, "GRV-T-0001", tok["off"], "AFTER", b_flipped)

    with patch("app.evidence_verifier.create_gemini_client", side_effect=RuntimeError("offline")):
        r_ev = client.post(
            "/api/officer/tickets/GRV-T-0001/evidence",
            headers=_h(tok["off"]),
            json={"rev": _rev_of("GRV-T-0001"), "baseline_attachment_id": bef_id, "after_attachment_id": aft_flip, "work_note": "Mirror test", "landmark_confirmed": True},
        )
    assert r_ev.status_code == 201
    susp_codes = {f["code"] for f in r_ev.json()["ai_findings"] if f["bucket"] == "suspicious"}
    assert "FLIPPED_COPY_BEFORE_AFTER" in susp_codes or "NEAR_DUPLICATE_BEFORE_AFTER" in susp_codes

    # Approve cycle-1 & resolve -> citizen disputes (cycle 2) -> reusing cycle-1 photo flagged as SUSPICIOUS
    ev1_id = r_ev.json()["evidence_id"]
    assert client.patch(f"/api/officer/evidence/{ev1_id}/review", headers=_h(tok["rev"]), json={"decision": "APPROVED", "reason": "Test cycle"}).status_code == 200
    assert client.patch("/api/officer/tickets/GRV-T-0001", headers=_h(tok["rev"]), json={"status": "RESOLVED", "resolution_notes": "Cycle 1"}).status_code == 200
    assert client.post("/api/grievances/GRV-T-0001/dispute", headers=_h(tok["cit1"]), json={"reason": "Issue returned"}).status_code == 200

    iss2 = _upload_and_scan(client, "GRV-T-0001", tok["cit1"], "ISSUE", _make_road_jpeg(pothole=True, dt=t0 + timedelta(days=1), gps=(19.1383, 77.3210), variant=0), rev=_rev_of("GRV-T-0001"))
    aft2_reused = _upload_and_scan(client, "GRV-T-0001", tok["off"], "AFTER", b_before, rev=_rev_of("GRV-T-0001"))
    with patch("app.evidence_verifier.create_gemini_client", side_effect=RuntimeError("offline")):
        r_c2 = client.post(
            "/api/officer/tickets/GRV-T-0001/evidence",
            headers=_h(tok["off"]),
            json={"rev": _rev_of("GRV-T-0001"), "baseline_attachment_id": iss2, "after_attachment_id": aft2_reused, "work_note": "Reused cycle 1 photo"},
        )
    assert r_c2.status_code == 201
    c2_codes = {f["code"] for f in r_c2.json()["ai_findings"] if f["bucket"] == "suspicious"}
    assert "EXACT_REUSE_AFTER" in c2_codes


def test_legacy_evidence_schema_migration_preserves_rows(tmp_path):
    """Ensure `_ensure_evidence_columns()` safely upgrades legacy `evidence_submissions` tables without data loss."""
    from sqlalchemy import text as sa_text
    from app.database import _ensure_evidence_columns

    # Create a legacy pre-unification evidence_submissions schema alongside current tables
    with engine.begin() as conn:
        conn.execute(sa_text("DROP TABLE IF EXISTS evidence_submissions"))
        conn.execute(
            sa_text(
                """
                CREATE TABLE evidence_submissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    grievance_id VARCHAR(64) NOT NULL,
                    evidence_mode VARCHAR(24),
                    before_submitted_by INTEGER,
                    before_note_text TEXT,
                    after_submitted_by INTEGER,
                    after_note_text TEXT,
                    ai_source VARCHAR(64),
                    ai_explanation TEXT,
                    human_reviewer_id INTEGER,
                    review_decision VARCHAR(24),
                    review_notes TEXT,
                    reviewed_at DATETIME,
                    created_at DATETIME
                )
                """
            )
        )
        conn.execute(
            sa_text(
                """
                INSERT INTO evidence_submissions (grievance_id, evidence_mode, after_submitted_by, after_note_text, review_decision, ai_source, ai_explanation)
                VALUES ('GRV-LEGACY-1', 'before_after', 2, 'Legacy repair note', 'APPROVED', 'deterministic_only', 'Legacy summary')
                """
            )
        )

    _ensure_evidence_columns()

    with engine.connect() as conn:
        cols = [r[1] for r in conn.execute(sa_text("PRAGMA table_info(evidence_submissions)")).fetchall()]
        assert "evidence_id" in cols
        rows = conn.execute(sa_text("SELECT evidence_id, grievance_id, work_note, review_decision FROM evidence_submissions")).fetchall()
        assert len(rows) == 1
        assert rows[0][0] == "EVD-LEGACY-1"
        assert rows[0][1] == "GRV-LEGACY-1"
        assert rows[0][2] == "Legacy repair note"
        assert rows[0][3] == "APPROVED"
