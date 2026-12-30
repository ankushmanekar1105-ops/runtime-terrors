"""
Automated tests for Extension 04: Field verification and anti-spoofing.

Runs completely offline (no live Gemini call required) using FastAPI TestClient
and an isolated temporary SQLite database.
"""
from __future__ import annotations

import io
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import ExifTags, Image, ImageDraw, ImageFilter, TiffImagePlugin

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

os.environ["DATABASE_URL"] = f"sqlite:///{(BACKEND_DIR / 'tests' / '_test_ext04.db').as_posix()}"

from app.database import Base, EvidenceSubmission, GrievanceTicket, SessionLocal, User, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.security import create_access_token, generate_salt, hash_secret  # noqa: E402


def _deg_to_dms(deg: float):
    d = int(abs(deg))
    mf = (abs(deg) - d) * 60.0
    m = int(mf)
    s = round((mf - m) * 60.0, 2)
    return (
        TiffImagePlugin.IFDRational(d, 1),
        TiffImagePlugin.IFDRational(m, 1),
        TiffImagePlugin.IFDRational(int(s * 100), 100),
    )


def _make_jpeg(scene: str, dt: datetime | None = None, lat: float | None = None, lon: float | None = None, blur: int = 0) -> bytes:
    img = Image.new("RGB", (480, 360), (140, 180, 230))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 160, 480, 360], fill=(88, 92, 96))
    draw.line([(240, 160), (240, 360)], fill=(240, 240, 220), width=5)
    if scene == "pothole":
        draw.ellipse([140, 210, 330, 315], fill=(28, 28, 30), outline=(120, 110, 100), width=4)
        draw.ellipse([180, 235, 290, 290], fill=(85, 110, 125))
    elif scene == "repaired":
        draw.rounded_rectangle([130, 200, 340, 325], radius=12, fill=(56, 58, 62), outline=(105, 108, 114), width=3)
        draw.line([(240, 200), (240, 325)], fill=(240, 240, 220), width=5)
    elif scene == "crop_pothole":
        p = Image.new("RGB", (480, 360), (140, 180, 230))
        d = ImageDraw.Draw(p)
        d.rectangle([0, 160, 480, 360], fill=(88, 92, 96))
        d.line([(240, 160), (240, 360)], fill=(240, 240, 220), width=5)
        d.ellipse([140, 210, 330, 315], fill=(28, 28, 30), outline=(120, 110, 100), width=4)
        d.ellipse([180, 235, 290, 290], fill=(85, 110, 125))
        img = p.crop((96, 72, 384, 288)).resize((480, 360))
    if blur > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur))

    exif = Image.Exif()
    if dt is not None:
        stamp = dt.strftime("%Y:%m:%d %H:%M:%S")
        exif[306] = stamp
        exif.get_ifd(ExifTags.IFD.Exif)[36867] = stamp
    if lat is not None and lon is not None:
        gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
        gps[1] = "N" if lat >= 0 else "S"
        gps[2] = _deg_to_dms(lat)
        gps[3] = "E" if lon >= 0 else "W"
        gps[4] = _deg_to_dms(lon)

    buf = io.BytesIO()
    if dt is not None or (lat is not None and lon is not None):
        img.save(buf, format="JPEG", quality=92, exif=exif.tobytes())
    else:
        img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


@pytest.fixture()
def env():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()

    s1, s2, s3 = generate_salt(), generate_salt(), generate_salt()
    c1 = User(role="CITIZEN", mobile_number="9000000001", name="Citizen One", taluka="Nanded", salt=s1, password_hash=hash_secret("1234", s1))
    c2 = User(role="CITIZEN", mobile_number="9000000002", name="Citizen Two", taluka="Nanded", salt=s2, password_hash=hash_secret("1234", s2))
    off = User(role="OFFICER", email="officer@nanded.gov.in", name="Duty Officer", taluka="Nanded", salt=s3, password_hash=hash_secret("Pass1234!", s3))
    db.add_all([c1, c2, off])
    db.commit()
    for u in (c1, c2, off):
        db.refresh(u)

    filed = datetime(2026, 12, 28, 9, 0, 0)
    for gid in ("GRV-T-0001", "GRV-T-0002", "GRV-T-0003", "GRV-T-0004"):
        db.add(
            GrievanceTicket(
                grievance_id=gid,
                citizen_user_id=c1.id,
                citizen_name=c1.name,
                raw_text="Damaged road pothole near Ward 4 bus stand.",
                masked_text="Damaged road pothole near Ward 4 bus stand.",
                ai_summary="Pothole near Ward 4 bus stand.",
                category_id="C001",
                department_id="D001",
                department="Public Works Department",
                taluka="Nanded",
                locality="Ward 4",
                priority="HIGH",
                status="IN_PROGRESS",
                created_at=filed,
                updated_at=filed,
            )
        )
    db.commit()
    tokens = {
        "c1": create_access_token(c1.id, "CITIZEN", c1.mobile_number, c1.name, c1.taluka),
        "c2": create_access_token(c2.id, "CITIZEN", c2.mobile_number, c2.name, c2.taluka),
        "off": create_access_token(off.id, "OFFICER", off.email, off.name, off.taluka),
    }
    db.close()

    client = TestClient(app)
    return client, tokens


def _auth(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_case_a_plausible_repair_and_image_download(env):
    client, tok = env
    t0 = datetime(2026, 12, 28, 9, 30, 0, tzinfo=timezone.utc)
    b_bytes = _make_jpeg("pothole", t0, 19.1383, 77.3210)
    a_bytes = _make_jpeg("repaired", t0 + timedelta(hours=12), 19.1395, 77.3220)

    r_b = client.post(
        "/api/grievances/GRV-T-0001/evidence/before",
        headers=_auth(tok["c1"]),
        files={"before_photo": ("before.jpg", b_bytes, "image/jpeg")},
        data={"note_text": "Pothole near stop"},
    )
    assert r_b.status_code == 201, r_b.text
    assert r_b.json()["before_photo"]["available"] is True
    assert r_b.json()["before_photo"]["sha256"]

    r_a = client.post(
        "/api/officer/tickets/GRV-T-0001/evidence/after",
        headers=_auth(tok["off"]),
        files={"after_photo": ("after.jpg", a_bytes, "image/jpeg")},
        data={"note_text": "Patched road", "use_ai": "false"},
    )
    assert r_a.status_code == 201, r_a.text
    body = r_a.json()
    assert body["ai_verdict"] == "PLAUSIBLE"
    assert body["needs_human_review"] is False
    assert "cannot prove" in body["ai_disclaimer"].lower()
    assert len(body["matched"]) >= 2
    assert body["suspicious"] == []

    # Authenticated download succeeds for owner & officer, denied for other citizen
    dl_url = body["after_photo"]["download_url"]
    assert client.get(dl_url, headers=_auth(tok["c1"])).status_code == 200
    assert client.get(dl_url, headers=_auth(tok["off"])).status_code == 200
    assert client.get(dl_url, headers=_auth(tok["c2"])).status_code == 403


def test_case_b_reused_exact_and_cropped_photos_escalate_to_human_review(env):
    client, tok = env
    t0 = datetime(2026, 12, 28, 9, 30, 0, tzinfo=timezone.utc)
    b_bytes = _make_jpeg("pothole", t0, 19.1383, 77.3210)
    crop_bytes = _make_jpeg("crop_pothole", t0 - timedelta(hours=3), 19.8762, 75.3433)

    # Exact reuse on GRV-T-0002
    assert client.post(
        "/api/grievances/GRV-T-0002/evidence/before",
        headers=_auth(tok["c1"]),
        files={"before_photo": ("before.jpg", b_bytes, "image/jpeg")},
    ).status_code == 201
    r_reuse = client.post(
        "/api/officer/tickets/GRV-T-0002/evidence/after",
        headers=_auth(tok["off"]),
        files={"after_photo": ("same.jpg", b_bytes, "image/jpeg")},
        data={"use_ai": "false"},
    )
    assert r_reuse.status_code == 201
    body_reuse = r_reuse.json()
    assert body_reuse["ai_verdict"] == "SUSPICIOUS"
    assert body_reuse["needs_human_review"] is True
    assert body_reuse["ticket_status"] == "HUMAN_REVIEW"
    codes = {s["code"] for s in body_reuse["suspicious"]}
    assert "IDENTICAL_BEFORE_AFTER" in codes

    # Cropped copy + GPS mismatch + reversed timestamp on GRV-T-0003
    assert client.post(
        "/api/grievances/GRV-T-0003/evidence/before",
        headers=_auth(tok["c1"]),
        files={"before_photo": ("before.jpg", b_bytes, "image/jpeg")},
    ).status_code == 201
    r_crop = client.post(
        "/api/officer/tickets/GRV-T-0003/evidence/after",
        headers=_auth(tok["off"]),
        files={"after_photo": ("crop.jpg", crop_bytes, "image/jpeg")},
        data={"use_ai": "false"},
    )
    assert r_crop.status_code == 201
    body_crop = r_crop.json()
    assert body_crop["ai_verdict"] == "SUSPICIOUS"
    assert body_crop["needs_human_review"] is True
    assert body_crop["ticket_status"] == "HUMAN_REVIEW"
    crop_codes = {s["code"] for s in body_crop["suspicious"]}
    assert "GPS_PAIR_MISMATCH" in crop_codes
    assert "AFTER_BEFORE_TIME_REVERSED" in crop_codes


def test_case_c_missing_exif_and_blurry_is_uncertain_not_suspicious(env):
    client, tok = env
    t0 = datetime(2026, 12, 28, 9, 30, 0, tzinfo=timezone.utc)
    b_bytes = _make_jpeg("pothole", t0, 19.1383, 77.3210)
    blurry_no_exif = _make_jpeg("repaired", None, None, None, blur=8)

    assert client.post(
        "/api/grievances/GRV-T-0004/evidence/before",
        headers=_auth(tok["c1"]),
        files={"before_photo": ("before.jpg", b_bytes, "image/jpeg")},
    ).status_code == 201
    r = client.post(
        "/api/officer/tickets/GRV-T-0004/evidence/after",
        headers=_auth(tok["off"]),
        files={"after_photo": ("blur.jpg", blurry_no_exif, "image/jpeg")},
        data={"use_ai": "false"},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["ai_verdict"] == "NEEDS_MORE_EVIDENCE"
    assert body["needs_human_review"] is True
    assert body["ticket_status"] == "HUMAN_REVIEW"
    assert body["suspicious"] == []  # Never labeled fraud!
    uncertain_codes = {u["code"] for u in body["uncertain"]}
    assert "MISSING_AFTER_TIMESTAMP" in uncertain_codes
    assert "MISSING_AFTER_GPS" in uncertain_codes

    # Human reviewer can request more evidence, reject, or approve
    ev_id = body["id"]
    r_req = client.patch(
        f"/api/officer/evidence/{ev_id}/review",
        headers=_auth(tok["off"]),
        json={"decision": "REQUEST_MORE_EVIDENCE", "review_notes": "Please retake in daylight."},
    )
    assert r_req.status_code == 200
    assert r_req.json()["review_decision"] == "REQUEST_MORE_EVIDENCE"

    r_app = client.patch(
        f"/api/officer/evidence/{ev_id}/review",
        headers=_auth(tok["off"]),
        json={"decision": "APPROVED", "review_notes": "Verified on field inspection."},
    )
    assert r_app.status_code == 200
    assert r_app.json()["review_decision"] == "APPROVED"
    assert r_app.json()["needs_human_review"] is False


def test_rbac_and_invalid_image_rejection(env):
    client, tok = env
    t0 = datetime(2026, 12, 28, 9, 30, 0, tzinfo=timezone.utc)
    valid = _make_jpeg("pothole", t0, 19.1383, 77.3210)

    # Citizen 2 cannot upload before photo for Citizen 1's grievance
    assert client.post(
        "/api/grievances/GRV-T-0001/evidence/before",
        headers=_auth(tok["c2"]),
        files={"before_photo": ("b.jpg", valid, "image/jpeg")},
    ).status_code == 403

    # Citizen cannot call officer after-photo endpoint
    assert client.post(
        "/api/officer/tickets/GRV-T-0001/evidence/after",
        headers=_auth(tok["c1"]),
        files={"after_photo": ("a.jpg", valid, "image/jpeg")},
    ).status_code == 403

    # Non-image bytes rejected
    assert client.post(
        "/api/grievances/GRV-T-0001/evidence/before",
        headers=_auth(tok["c1"]),
        files={"before_photo": ("fake.jpg", b"not an image at all", "image/jpeg")},
    ).status_code == 400
