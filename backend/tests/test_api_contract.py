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
