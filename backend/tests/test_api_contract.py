"""Storage & attachment API contract tests (S3-compatible boto3 + local fallback).

Covers:
1. Valid image upload -> DB row in `attachments` with opaque `object_key` + bytes written to mocked S3 (and local fallback).
2. Preview/download returns 200 with matching Content-Type and bytes (plus presigned URL redirect on S3).
3. Storage failure prevents orphaned `attachments` row and returns 503 cleanly.
4. Invalid extension/type returns 415, empty file returns 400.
"""
from __future__ import annotations

import io
import os
import struct
import sys
import tempfile
import uuid
import zlib
from pathlib import Path
from unittest.mock import MagicMock

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

_tmp_db = tempfile.NamedTemporaryFile(suffix="_contract.db", delete=False)
_tmp_db.close()
os.environ["DATABASE_URL"] = "sqlite:///" + _tmp_db.name.replace("\\", "/")
os.environ["DATABASE_URL_DIRECT"] = os.environ["DATABASE_URL"]

from fastapi.testclient import TestClient  # noqa: E402

from app import storage as storage_mod  # noqa: E402
from app.database import Attachment, Base, CitizenDraft, SessionLocal, User, engine, init_db_and_load_csvs  # noqa: E402
from app.main import app  # noqa: E402
from app.security import create_access_token, generate_salt, hash_secret  # noqa: E402


def _make_png(width: int = 8, height: int = 8, rgb: tuple[int, int, int] = (20, 120, 220)) -> bytes:
    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    raw_rows = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw_rows)) + chunk(b"IEND", b"")


@pytest.fixture(autouse=True)
def _clean_db_and_storage(monkeypatch, tmp_path):
    Base.metadata.drop_all(bind=engine)
    init_db_and_load_csvs()
    storage_mod.reset_s3_client_cache()
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path / "storage_uploads"))
    for k in ("AWS_ENDPOINT_URL_S3", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION", "STORAGE_BUCKET"):
        monkeypatch.delenv(k, raising=False)
    yield
    storage_mod.reset_s3_client_cache()


def _create_citizen_and_draft():
    db = SessionLocal()
    try:
        salt = generate_salt()
        u = User(
            role="CITIZEN",
            mobile_number="9888777666",
            email=None,
            name="Storage Test Citizen",
            district="Nanded",
            taluka="Nanded",
            salt=salt,
            password_hash=hash_secret("1234", salt),
            is_active=True,
            is_verified=True,
            mfa_enabled=False,
            session_version=1,
        )
        db.add(u)
        db.flush()
        draft = CitizenDraft(
            draft_id=f"DRF-{uuid.uuid4().hex[:12]}",
            citizen_user_id=u.id,
            raw_text="Pothole near test road",
            taluka="Nanded",
            locality="Ward 1",
            status="SAVED",
        )
        db.add(draft)
        db.commit()
        token = create_access_token(
            user_id=u.id,
            role=u.role,
            identifier=u.mobile_number,
            name=u.name,
            taluka=u.taluka,
            session_version=1,
            district=u.district,
        )
        return u.id, draft.draft_id, {"Authorization": f"Bearer {token}"}
    finally:
        db.close()


def _make_fake_s3_client(bucket_store: dict[str, tuple[bytes, str]]):
    fake = MagicMock()

    def put_object(Bucket, Key, Body, ContentType):
        bucket_store[f"{Bucket}/{Key}"] = (Body, ContentType)
        return {"ETag": '"mock"'}

    def get_object(Bucket, Key):
        full = f"{Bucket}/{Key}"
        if full not in bucket_store:
            from botocore.exceptions import ClientError

            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "Not found"}}, "GetObject")
        data, ctype = bucket_store[full]
        return {"Body": io.BytesIO(data), "ContentType": ctype}

    def delete_object(Bucket, Key):
        bucket_store.pop(f"{Bucket}/{Key}", None)
        return {}

    def generate_presigned_url(ClientMethod, Params, ExpiresIn):
        return f"https://s3.mock.local/{Params['Bucket']}/{Params['Key']}?expires={ExpiresIn}"

    fake.put_object.side_effect = put_object
    fake.get_object.side_effect = get_object
    fake.delete_object.side_effect = delete_object
    fake.generate_presigned_url.side_effect = generate_presigned_url
    return fake


def test_upload_scan_and_preview_with_mocked_s3(monkeypatch):
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://s3.mock.local")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-ak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-sk")
    monkeypatch.setenv("AWS_REGION", "ap-southeast-1")
    monkeypatch.setenv("STORAGE_BUCKET", "uploads")

    store: dict[str, tuple[bytes, str]] = {}
    fake_s3 = _make_fake_s3_client(store)
    monkeypatch.setattr(storage_mod, "_get_s3_client", lambda _cfg: fake_s3)

    _, draft_id, hdr = _create_citizen_and_draft()
    png = _make_png()

    with TestClient(app) as client:
        # 1. Upload valid image -> row inserted with object_key & bytes stored in S3 with ContentType
        up = client.post(
            f"/api/grievances/drafts/{draft_id}/images",
            files={"file": ("pothole.png", png, "image/png")},
            headers={**hdr, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert up.status_code == 202, up.text
        att_id = up.json()["attachment_id"]

        db = SessionLocal()
        att = db.query(Attachment).filter(Attachment.attachment_id == att_id).first()
        assert att is not None and att.object_key.startswith("quarantine/")
        assert f"uploads/{att.object_key}" in store
        stored_bytes, stored_ctype = store[f"uploads/{att.object_key}"]
        assert stored_bytes == png
        assert stored_ctype == "image/png"
        db.close()

        # 2. Scan -> sanitized preview stored in S3; content endpoint returns 200 matching mime & bytes
        sc = client.post(f"/api/attachments/{att_id}/scan", headers=hdr)
        assert sc.status_code == 200 and sc.json()["scan_status"] == "CLEAN"

        prev = client.get(f"/api/attachments/{att_id}/content", headers=hdr)
        assert prev.status_code == 200
        assert prev.headers["content-type"].startswith("image/png")
        assert prev.content.startswith(b"\x89PNG\r\n\x1a\n")

        # Presigned GET redirect works when ?redirect=1 on S3
        redir = client.get(f"/api/attachments/{att_id}/content?redirect=1", headers=hdr, follow_redirects=False)
        assert redir.status_code == 307
        assert redir.headers["location"].startswith("https://s3.mock.local/uploads/previews/")


def test_upload_and_preview_local_fallback():
    assert storage_mod.is_s3_enabled() is False
    _, draft_id, hdr = _create_citizen_and_draft()
    png = _make_png()

    with TestClient(app) as client:
        up = client.post(
            f"/api/grievances/drafts/{draft_id}/images",
            files={"file": ("photo.png", png, "image/png")},
            headers={**hdr, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert up.status_code == 202, up.text
        att_id = up.json()["attachment_id"]

        db = SessionLocal()
        att = db.query(Attachment).filter(Attachment.attachment_id == att_id).first()
        local_path = storage_mod.get_local_storage_dir() / att.object_key
        assert local_path.exists() and local_path.read_bytes() == png
        db.close()

        assert client.post(f"/api/attachments/{att_id}/scan", headers=hdr).status_code == 200
        prev = client.get(f"/api/attachments/{att_id}/content", headers=hdr)
        assert prev.status_code == 200 and prev.headers["content-type"].startswith("image/png")


def test_storage_failure_prevents_orphaned_attachment_row(monkeypatch):
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://s3.mock.local")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-ak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-sk")
    monkeypatch.setenv("AWS_REGION", "ap-southeast-1")
    monkeypatch.setenv("STORAGE_BUCKET", "uploads")

    broken = MagicMock()
    broken.put_object.side_effect = RuntimeError("S3 unreachable")
    monkeypatch.setattr(storage_mod, "_get_s3_client", lambda _cfg: broken)

    _, draft_id, hdr = _create_citizen_and_draft()

    with TestClient(app) as client:
        res = client.post(
            f"/api/grievances/drafts/{draft_id}/images",
            files={"file": ("pothole.png", _make_png(), "image/png")},
            headers={**hdr, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert res.status_code == 503, res.text

    db = SessionLocal()
    assert db.query(Attachment).count() == 0
    db.close()


def test_invalid_file_type_and_empty_file_rejected():
    _, draft_id, hdr = _create_citizen_and_draft()

    with TestClient(app) as client:
        # Empty file -> 400
        empty = client.post(
            f"/api/grievances/drafts/{draft_id}/images",
            files={"file": ("empty.png", b"", "image/png")},
            headers={**hdr, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert empty.status_code == 400, empty.text

        # Disallowed extension -> 415
        bad_ext = client.post(
            f"/api/grievances/drafts/{draft_id}/images",
            files={"file": ("doc.pdf", b"%PDF-1.4 fake", "application/pdf")},
            headers={**hdr, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert bad_ext.status_code == 415, bad_ext.text

        # Disallowed SVG disguised with .png extension -> 415
        bad_svg = client.post(
            f"/api/grievances/drafts/{draft_id}/images",
            files={"file": ("evil.png", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "image/png")},
            headers={**hdr, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert bad_svg.status_code == 415, bad_svg.text

    db = SessionLocal()
    assert db.query(Attachment).count() == 0
    db.close()


def test_png_with_xmp_xml_metadata_accepted_and_stripped():
    def chunk(ctype: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

    raw_rows = b"".join(b"\x00" + bytes((10, 20, 30)) * 8 for _ in range(8))
    ihdr = struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)
    xmp = b'<?xpacket begin=""?><x:xmpmeta xmlns:x="adobe:ns:meta/"><svg/></x:xmpmeta>'
    png_with_xmp = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"tEXt", b"XML:com.adobe.xmp\x00" + xmp) + chunk(b"IDAT", zlib.compress(raw_rows)) + chunk(b"IEND", b"")

    _, draft_id, hdr = _create_citizen_and_draft()
    with TestClient(app) as client:
        up = client.post(
            f"/api/grievances/drafts/{draft_id}/images",
            files={"file": ("1-1-1.png", png_with_xmp, "image/png")},
            headers={**hdr, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert up.status_code == 202, up.text
        att_id = up.json()["attachment_id"]
        assert client.post(f"/api/attachments/{att_id}/scan", headers=hdr).status_code == 200
        prev = client.get(f"/api/attachments/{att_id}/content", headers=hdr)
        assert prev.status_code == 200
        assert b"xmpmeta" not in prev.content and b"<svg" not in prev.content


def test_similar_and_delete_citizen_grievance():
    _, _, hdr = _create_citizen_and_draft()
    with TestClient(app) as client:
        sim = client.get("/api/grievances/similar", headers=hdr)
        assert sim.status_code == 200 and isinstance(sim.json(), dict)

        sub = client.post(
            "/api/grievances/submit",
            json={
                "raw_text": "Pothole near test delete road",
                "masked_text": "Pothole near test delete road",
                "category_id": "C001",
                "department": "Public Works Department",
                "taluka": "Nanded",
                "locality": "Urban: Test",
                "summary": "Delete test",
                "priority": "MEDIUM",
                "estimated_sla_hours": 72,
            },
            headers={**hdr, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert sub.status_code == 201, sub.text
        gid = sub.json()["grievance_id"]

        d_res = client.delete(f"/api/grievances/{gid}", headers=hdr)
        assert d_res.status_code == 200 and d_res.json()["deleted"] is True
        assert client.get(f"/api/grievances/{gid}", headers=hdr).status_code == 404


def _create_staff_user(role: str, email: str, name: str, department_id: str, taluka: str = "Nanded"):
    db = SessionLocal()
    try:
        salt = generate_salt()
        u = User(
            role=role,
            email=email,
            name=name,
            district="Nanded",
            department_id=department_id,
            taluka=taluka,
            salt=salt,
            password_hash=hash_secret("StrongPass123!", salt),
            is_active=True,
            is_verified=True,
            mfa_enabled=False,
            session_version=1,
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        token = create_access_token(
            user_id=u.id,
            role=u.role,
            identifier=u.email,
            name=u.name,
            taluka=u.taluka,
            session_version=1,
            district=u.district,
            department_id=u.department_id,
        )
        return u.id, {"Authorization": f"Bearer {token}"}
    finally:
        db.close()


def test_department_scoped_assignment_and_conflict_routing():
    from app.database import AuditLog, GrievanceTicket

    _, _, cit_hdr = _create_citizen_and_draft()
    _, sup_d001_hdr = _create_staff_user("SUPERVISOR", "sup.d001@test.gov", "Sup Road", "D001", "Nanded")
    _, sup_d002_hdr = _create_staff_user("SUPERVISOR", "sup.d002@test.gov", "Sup Water", "D002", "Nanded")
    do_d001_id, do_d001_hdr = _create_staff_user("DUTY_OFFICER", "do.d001@test.gov", "Duty Road", "D001", "Nanded")
    do_d002_id, do_d002_hdr = _create_staff_user("DUTY_OFFICER", "do.d002@test.gov", "Duty Water", "D002", "Nanded")

    with TestClient(app) as client:
        # 1) Clean (no-conflict) complaint -> auto-assigned directly to D001 duty officer, excluded from supervisor queue
        clean_res = client.post(
            "/api/grievances/submit",
            json={
                "raw_text": "Small pothole near Shivaji Chowk",
                "masked_text": "Small pothole near Shivaji Chowk",
                "category_id": "C001",
                "department": "Public Works Department",
                "taluka": "Nanded",
                "locality": "Urban: Shivaji Chowk",
                "summary": "Clean pothole report",
                "priority": "MEDIUM",
                "estimated_sla_hours": 120,
                "confidence": 0.92,
                "draft_source": "gemini",
            },
            headers={**cit_hdr, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert clean_res.status_code == 201, clean_res.text
        clean_gid = clean_res.json()["grievance_id"]

        db = SessionLocal()
        clean_tk = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == clean_gid).first()
        assert clean_tk is not None
        assert clean_tk.has_conflict is False
        assert clean_tk.assigned_to_user_id == do_d001_id
        assert clean_tk.assigned_role == "DUTY_OFFICER"
        assert clean_tk.assigned_at is not None
        db.close()

        # Duty officer D001 sees clean ticket; supervisor D001 MUST NOT see clean conflict-free ticket
        do1_list = client.get("/api/officer/tickets", headers=do_d001_hdr)
        assert do1_list.status_code == 200
        assert clean_gid in [t["grievance_id"] for t in do1_list.json()["tickets"]]

        sup1_list = client.get("/api/officer/tickets", headers=sup_d001_hdr)
        assert sup1_list.status_code == 200
        assert clean_gid not in [t["grievance_id"] for t in sup1_list.json()["tickets"]]

        # 2) Conflicted complaint (low confidence + offline_fallback) -> routed strictly to D001 supervisor
        conf_res = client.post(
            "/api/grievances/submit",
            json={
                "raw_text": "Unclear road collapse complaint needing review",
                "masked_text": "Unclear road collapse complaint needing review",
                "category_id": "C001",
                "department": "Public Works Department",
                "taluka": "Nanded",
                "locality": "Urban: Station Road",
                "summary": "Ambiguous road complaint",
                "priority": "HIGH",
                "estimated_sla_hours": 120,
                "confidence": 0.35,
                "draft_source": "offline_fallback",
            },
            headers={**cit_hdr, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert conf_res.status_code == 201, conf_res.text
        conf_gid = conf_res.json()["grievance_id"]

        sup1_conf = client.get("/api/officer/tickets", headers=sup_d001_hdr).json()["tickets"]
        sup1_ids = [t["grievance_id"] for t in sup1_conf]
        assert conf_gid in sup1_ids
        conf_item = next(t for t in sup1_conf if t["grievance_id"] == conf_gid)
        assert conf_item["has_conflict"] is True
        assert conf_item["conflict_reason"]

        # Different department supervisor (D002) MUST NOT see D001's conflict complaint
        sup2_ids = [t["grievance_id"] for t in client.get("/api/officer/tickets", headers=sup_d002_hdr).json()["tickets"]]
        assert conf_gid not in sup2_ids

        # Duty officer D001 does NOT see it before supervisor assigns it
        assert conf_gid not in [t["grievance_id"] for t in client.get("/api/officer/tickets", headers=do_d001_hdr).json()["tickets"]]

        # Duty officer dropdown is department-scoped
        do_opts = client.get("/api/supervisor/duty-officers", headers=sup_d001_hdr)
        assert do_opts.status_code == 200
        opt_ids = [o["user_id"] for o in do_opts.json()["duty_officers"]]
        assert do_d001_id in opt_ids
        assert do_d002_id not in opt_ids

        # 3) Cross-department assignment MUST be blocked; unauthorized role MUST be blocked
        bad_role = client.post(
            f"/api/supervisor/tickets/{conf_gid}/assign",
            json={"duty_officer_user_id": do_d001_id},
            headers=do_d001_hdr,
        )
        assert bad_role.status_code == 403

        cross_dept = client.post(
            f"/api/supervisor/tickets/{conf_gid}/assign",
            json={"duty_officer_user_id": do_d002_id},
            headers=sup_d001_hdr,
        )
        assert cross_dept.status_code == 403

        cross_sup = client.post(
            f"/api/supervisor/tickets/{conf_gid}/assign",
            json={"duty_officer_user_id": do_d002_id},
            headers=sup_d002_hdr,
        )
        assert cross_sup.status_code == 403

        # Same-department supervisor assigns conflicted complaint to D001 duty officer
        ok_assign = client.post(
            f"/api/supervisor/tickets/{conf_gid}/assign",
            json={"duty_officer_user_id": do_d001_id, "note": "Please inspect site today."},
            headers=sup_d001_hdr,
        )
        assert ok_assign.status_code == 200, ok_assign.text
        assert ok_assign.json()["assigned_to_user_id"] == do_d001_id
        assert ok_assign.json()["assigned_role"] == "DUTY_OFFICER"

        # 4) Once assigned, complaint appears in that duty officer's dashboard & audit log preserves grievance_id
        do1_after = [t["grievance_id"] for t in client.get("/api/officer/tickets", headers=do_d001_hdr).json()["tickets"]]
        assert conf_gid in do1_after
        assert conf_gid not in [t["grievance_id"] for t in client.get("/api/officer/tickets", headers=do_d002_hdr).json()["tickets"]]

        db = SessionLocal()
        audit_types = {
            a.action_type
            for a in db.query(AuditLog).filter(AuditLog.grievance_id == conf_gid).all()
        }
        assert "AUTO_ROUTED_TO_SUPERVISOR" in audit_types
        assert "SUPERVISOR_ASSIGNED_TO_DUTY_OFFICER" in audit_types
        db.close()


def _make_jpeg_bytes(color=(130, 180, 230), draw_pothole=True, unrelated=False) -> bytes:
    from PIL import Image, ImageDraw

    if unrelated:
        im = Image.new("RGB", (400, 300), (40, 160, 60))
        d = ImageDraw.Draw(im)
        d.ellipse([80, 60, 260, 240], fill=(220, 40, 40))
    else:
        im = Image.new("RGB", (400, 300), color)
        d = ImageDraw.Draw(im)
        d.rectangle([0, 110, 400, 300], fill=(86, 90, 96))
        d.line([(90, 110), (10, 300)], fill=(220, 220, 210), width=5)
        d.line([(310, 110), (390, 300)], fill=(220, 220, 210), width=5)
        if draw_pothole:
            d.ellipse([130, 180, 270, 260], fill=(30, 28, 26))
        else:
            d.rounded_rectangle([125, 175, 275, 265], radius=10, fill=(65, 68, 72))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _upload_scan_case_img(client: TestClient, gid: str, hdr: dict, purpose: str, raw: bytes, rev: int) -> str:
    r = client.post(
        f"/api/grievances/{gid}/images",
        headers={**hdr, "Idempotency-Key": str(uuid.uuid4())},
        data={"purpose": purpose, "rev": str(rev)},
        files={"file": ("photo.jpg", raw, "image/jpeg")},
    )
    assert r.status_code == 202, r.text
    att_id = r.json()["attachment_id"]
    rs = client.post(f"/api/attachments/{att_id}/scan", headers=hdr)
    assert rs.status_code == 200, rs.text
    return att_id


def test_e4_verification_five_attempt_escalation_and_blocked_reassign():
    from unittest.mock import patch
    from app.database import AuditLog, GrievanceTicket, InAppNotification

    _, _, cit_hdr = _create_citizen_and_draft()
    sup_id, sup_hdr = _create_staff_user("SUPERVISOR", "sup.e4@test.gov", "Sup E4", "D001", "Nanded")
    do1_id, do1_hdr = _create_staff_user("DUTY_OFFICER", "do1.e4@test.gov", "Duty One", "D001", "Nanded")
    do2_id, do2_hdr = _create_staff_user("DUTY_OFFICER", "do2.e4@test.gov", "Duty Two", "D001", "Nanded")

    b_pothole = _make_jpeg_bytes(draw_pothole=True)
    b_unrelated = _make_jpeg_bytes(unrelated=True)

    with TestClient(app) as client, patch("app.evidence_verifier.create_gemini_client", side_effect=RuntimeError("offline")):
        sub = client.post(
            "/api/grievances/submit",
            json={
                "raw_text": "Pothole near E4 test street",
                "masked_text": "Pothole near E4 test street",
                "category_id": "C001",
                "department": "Public Works Department",
                "taluka": "Nanded",
                "locality": "Urban: E4 Test",
                "summary": "E4 pothole",
                "priority": "HIGH",
                "estimated_sla_hours": 96,
                "confidence": 0.91,
                "draft_source": "gemini",
            },
            headers={**cit_hdr, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert sub.status_code == 201, sub.text
        gid = sub.json()["grievance_id"]

        # Upload baseline ISSUE photo by citizen (no EXIF)
        iss_att = _upload_scan_case_img(client, gid, cit_hdr, "ISSUE", b_pothole, rev=1)

        # Unrelated scene + missing EXIF -> SUSPICIOUS cleanly (no 500), increments attempt 1/5
        det = client.get(f"/api/grievances/{gid}", headers=do1_hdr).json()
        unrel_att = _upload_scan_case_img(client, gid, do1_hdr, "AFTER", b_unrelated, rev=det["rev"])
        ev1 = client.post(
            f"/api/officer/tickets/{gid}/evidence",
            headers=do1_hdr,
            json={
                "rev": client.get(f"/api/grievances/{gid}", headers=do1_hdr).json()["rev"],
                "baseline_attachment_id": iss_att,
                "after_attachment_id": unrel_att,
                "work_note": "Attempt 1 unrelated photo",
            },
        )
        assert ev1.status_code == 201, ev1.text
        b1 = ev1.json()
        assert b1["verdict"] == "SUSPICIOUS"
        assert b1["difference_score"] is not None and b1["difference_score"] > 0.20
        assert b1["attempt_count"] == 1
        assert b1["remaining_attempts"] == 4
        assert b1["escalated_to_supervisor"] is False
        assert any(f["code"] == "UNRELATED_SCENE_MISMATCH" for f in b1["ai_findings"] if f["bucket"] == "suspicious")

        # Attempts 2-5 with identical before/after photo -> SUSPICIOUS, attempt 5 locks & escalates
        for expected_attempt in range(2, 6):
            cur_rev = client.get(f"/api/grievances/{gid}", headers=do1_hdr).json()["rev"]
            same_att = _upload_scan_case_img(client, gid, do1_hdr, "AFTER", b_pothole, rev=cur_rev)
            ev_n = client.post(
                f"/api/officer/tickets/{gid}/evidence",
                headers=do1_hdr,
                json={
                    "rev": client.get(f"/api/grievances/{gid}", headers=do1_hdr).json()["rev"],
                    "baseline_attachment_id": iss_att,
                    "after_attachment_id": same_att,
                    "work_note": f"Attempt {expected_attempt} reused photo",
                },
            )
            assert ev_n.status_code == 201, ev_n.text
            bn = ev_n.json()
            assert bn["verdict"] == "SUSPICIOUS"
            assert bn["attempt_count"] == expected_attempt
            assert bn["remaining_attempts"] == 5 - expected_attempt
            assert bn["difference_score"] == 0.0
            assert bn["escalated_to_supervisor"] is (expected_attempt == 5)

        # Verify closure is blocked and officer #1 is locked out (403)
        assert client.patch(
            f"/api/officer/tickets/{gid}",
            headers=sup_hdr,
            json={"status": "RESOLVED", "resolution_notes": "Premature close"},
        ).status_code == 409

        assert client.post(
            f"/api/officer/tickets/{gid}/evidence",
            headers=do1_hdr,
            json={
                "rev": client.get(f"/api/grievances/{gid}", headers=sup_hdr).json()["rev"],
                "work_note": "Trying after lock",
            },
        ).status_code == 403

        # Verify DB state, audit log, and supervisor notification
        db = SessionLocal()
        tk = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == gid).first()
        assert tk.has_conflict is True
        assert "E4_MAX_EVIDENCE_ATTEMPTS_EXCEEDED" in (tk.conflict_reason or "")
        assert tk.assigned_role == "SUPERVISOR"
        assert tk.assigned_to_user_id == sup_id
        assert tk.evidence_locked_for_user_id == do1_id
        assert do1_id in (tk.blocked_duty_officer_ids or [])
        assert db.query(AuditLog).filter(
            AuditLog.grievance_id == gid,
            AuditLog.action_type == "E4_EVIDENCE_MAX_ATTEMPTS_ESCALATED",
        ).count() == 1
        assert db.query(InAppNotification).filter(
            InAppNotification.user_id == sup_id,
            InAppNotification.grievance_id == gid,
            InAppNotification.notif_type == "E4_ESCALATION",
        ).count() == 1
        db.close()

        # Supervisor duty-officers endpoint marks blocked officer as disabled_for_ticket
        opts = client.get(f"/api/supervisor/duty-officers?grievance_id={gid}", headers=sup_hdr).json()["duty_officers"]
        by_id = {o["user_id"]: o for o in opts}
        assert by_id[do1_id]["disabled_for_ticket"] is True
        assert by_id[do2_id]["disabled_for_ticket"] is False

        # Reassigning back to blocked duty officer MUST be rejected (403)
        bad_reassign = client.post(
            f"/api/supervisor/tickets/{gid}/assign",
            json={"duty_officer_user_id": do1_id},
            headers=sup_hdr,
        )
        assert bad_reassign.status_code == 403

        # Reassigning to a different same-department duty officer succeeds & resets active counter while keeping do1 blocked
        ok_reassign = client.post(
            f"/api/supervisor/tickets/{gid}/assign",
            json={"duty_officer_user_id": do2_id, "note": "Fresh inspection required."},
            headers=sup_hdr,
        )
        assert ok_reassign.status_code == 200, ok_reassign.text
        assert ok_reassign.json()["assigned_to_user_id"] == do2_id

        ev_list_do2 = client.get(f"/api/grievances/{gid}/evidence", headers=do2_hdr).json()
        assert ev_list_do2["evidence_attempt_count"] == 0
        assert ev_list_do2["remaining_attempts"] == 5
        assert ev_list_do2["locked_for_current_user"] is False
        assert do1_id in ev_list_do2["blocked_duty_officer_ids"]
