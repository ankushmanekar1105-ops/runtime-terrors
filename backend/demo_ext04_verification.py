"""
Extension 04 — DEMO CHECK Script (Field Verification & Anti-Spoofing).

Generates realistic synthetic JPEG fixtures (with embedded EXIF timestamps & GPS)
under `backend/tests/fixtures/ext04/` and runs the full Extension 04 pipeline against
an isolated in-memory SQLite database using the existing `.env` Gemini API key
(never prints or hardcodes secrets).

Demonstrates:
- Case A: Plausible repair (distinct citizen BEFORE pothole + officer AFTER patched road,
          valid EXIF timestamp order & matching Nanded GPS) -> PLAUSIBLE
- Case B: Cropped/reused photo (officer uploads a cropped copy of the citizen's BEFORE photo
          with mismatched GPS) -> SUSPICIOUS + automatic HUMAN_REVIEW escalation
- Case C: Missing timestamp / blurry photo -> NEEDS_MORE_EVIDENCE (uncertain, NOT fraud!)
          + automatic HUMAN_REVIEW escalation

Usage (from repo root):
    backend/venv/bin/python backend/demo_ext04_verification.py
    backend/venv/bin/python backend/demo_ext04_verification.py --no-ai   # deterministic only
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from PIL import ExifTags, Image, ImageDraw, ImageFilter, TiffImagePlugin

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = Path(__file__).resolve().parent
FIXTURE_DIR = BACKEND_DIR / "tests" / "fixtures" / "ext04"

# Ensure backend package imports work and load existing .env
sys.path.insert(0, str(BACKEND_DIR))
load_dotenv(REPO_ROOT / ".env", override=False)
load_dotenv(BACKEND_DIR / ".env", override=False)

# Use isolated temp DB for demo so real data is untouched
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

import tempfile
import uuid
from app.database import Attachment, Base, EvidenceSubmission, GrievanceTicket, SessionLocal, engine  # noqa: E402
from app.evidence_verifier import verify_attachment_pair  # noqa: E402
from app.media_service import scan_and_sanitize_attachment, store_private_object, validate_and_inspect_image  # noqa: E402
import app.media_service as _media_mod  # noqa: E402


def _deg_to_dms_rational(deg: float):
    d = int(abs(deg))
    m_float = (abs(deg) - d) * 60.0
    m = int(m_float)
    s = round((m_float - m) * 60.0, 2)
    return (
        TiffImagePlugin.IFDRational(d, 1),
        TiffImagePlugin.IFDRational(m, 1),
        TiffImagePlugin.IFDRational(int(s * 100), 100),
    )


def _save_jpeg_with_exif(
    img: Image.Image,
    out_path: Path,
    dt_utc: datetime | None = None,
    lat: float | None = None,
    lon: float | None = None,
    quality: int = 92,
) -> bytes:
    exif = Image.Exif()
    if dt_utc is not None:
        stamp = dt_utc.strftime("%Y:%m:%d %H:%M:%S")
        exif[306] = stamp  # DateTime
        exif.get_ifd(ExifTags.IFD.Exif)[36867] = stamp  # DateTimeOriginal
    if lat is not None and lon is not None:
        gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
        gps_ifd[1] = "N" if lat >= 0 else "S"
        gps_ifd[2] = _deg_to_dms_rational(lat)
        gps_ifd[3] = "E" if lon >= 0 else "W"
        gps_ifd[4] = _deg_to_dms_rational(lon)

    buf = io.BytesIO()
    if dt_utc is not None or (lat is not None and lon is not None):
        img.save(buf, format="JPEG", quality=quality, exif=exif.tobytes())
    else:
        img.save(buf, format="JPEG", quality=quality)
    raw = buf.getvalue()
    out_path.write_bytes(raw)
    return raw


def _draw_road_scene(with_pothole: bool, variant: int = 0) -> Image.Image:
    """Create a structured street scene with lane markings, trees, curb, and pothole/patch."""
    sky_colors = [(132, 184, 236), (175, 205, 230), (120, 168, 222)]
    grass_colors = [(78, 126, 62), (96, 132, 68), (68, 112, 56)]
    road_colors = [(90, 92, 96), (98, 96, 92), (82, 86, 94)]
    v = variant % 3

    img = Image.new("RGB", (640, 480), sky_colors[v])
    d = ImageDraw.Draw(img)

    # Sky horizon & buildings (shift slightly per variant so distinct tickets look distinct)
    d.rectangle([0, 0, 640, 170], fill=sky_colors[v])
    b_shift = v * 28
    for x, h, col in [
        (20 + b_shift, 95, (186, 176, 164)),
        (130 - b_shift // 2, 120, (168, 160, 152)),
        (470 - b_shift // 2, 110, (192, 182, 170)),
        (560, 88 + (v * 14), (158, 150, 142)),
    ]:
        d.rectangle([x, 170 - h, x + 72, 170], fill=col, outline=(110, 102, 96), width=2)
        for wy in range(170 - h + 16, 156, 24):
            d.rectangle([x + 12, wy, x + 28, wy + 12], fill=(225, 238, 250))
            d.rectangle([x + 42, wy, x + 58, wy + 12], fill=(225, 238, 250))

    # Grass shoulders & curb
    d.rectangle([0, 170, 640, 480], fill=grass_colors[v])
    d.polygon([(140, 170), (500, 170), (630, 480), (10, 480)], fill=road_colors[v])
    d.line([(140, 170), (10, 480)], fill=(215, 212, 200), width=6)
    d.line([(500, 170), (630, 480)], fill=(215, 212, 200), width=6)

    # Road center dashed markings
    for y0, y1 in [(185, 215), (245, 285), (320, 375), (415, 470)]:
        d.line([(320, y0), (320, y1)], fill=(242, 240, 224), width=6)

    # Streetlamp pole for consistent landmark context
    pole_x = 520 if v == 0 else (110 if v == 1 else 495)
    d.rectangle([pole_x, 95, pole_x + 8, 300], fill=(64, 70, 76))
    d.rectangle([pole_x - 28, 95, pole_x + 8, 103], fill=(64, 70, 76))

    # Road asphalt texture stripes
    for y in range(180, 480, 18):
        d.line([(max(15, 140 - (y - 170) // 2), y), (min(625, 500 + (y - 170) // 2), y)], fill=(84, 86, 90), width=1)

    if with_pothole:
        px = 205 + (v * 15)
        d.ellipse([px, 290, px + 220, 405], fill=(42, 38, 36), outline=(128, 118, 108), width=5)
        d.ellipse([px + 30, 310, px + 190, 385], fill=(28, 30, 34))
        d.ellipse([px + 65, 332, px + 150, 368], fill=(95, 115, 128))
        d.line([(px, 345), (px - 35, 365)], fill=(35, 33, 30), width=3)
        d.line([(px + 220, 350), (px + 260, 375)], fill=(35, 33, 30), width=3)
        d.text((22, 20), f"DEMO: BEFORE (Site {v + 1} Damaged Road)", fill=(20, 28, 45))
    else:
        px = 195 + (v * 15)
        d.rounded_rectangle([px, 282, px + 240, 412], radius=16, fill=(58, 60, 64), outline=(108, 112, 118), width=3)
        d.line([(320, 320), (320, 375)], fill=(242, 240, 224), width=6)
        d.text((22, 20), f"DEMO: AFTER (Site {v + 1} Patched Road)", fill=(20, 28, 45))

    return img


def generate_fixtures() -> dict[str, Path]:
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    t_before = datetime(2026, 12, 28, 9, 30, 0, tzinfo=timezone.utc)
    t_after = t_before + timedelta(hours=18)

    # Nanded coordinates
    nanded_lat, nanded_lon = 19.1383, 77.3210
    nanded_near_lat, nanded_near_lon = 19.1401, 77.3228  # ~0.28 km away
    far_lat, far_lon = 19.8762, 75.3433  # Chhatrapati Sambhajinagar (~223 km away)

    a_before_img = _draw_road_scene(with_pothole=True, variant=0)
    a_after_img = _draw_road_scene(with_pothole=False, variant=0)

    b_before_img = _draw_road_scene(with_pothole=True, variant=1)
    c_before_img = _draw_road_scene(with_pothole=True, variant=2)
    c_after_img = _draw_road_scene(with_pothole=False, variant=2)

    paths = {
        "a_before": FIXTURE_DIR / "case_a_before_pothole.jpg",
        "a_after": FIXTURE_DIR / "case_a_after_repaired.jpg",
        "b_before": FIXTURE_DIR / "case_b_before_pothole.jpg",
        "b_after_cropped": FIXTURE_DIR / "case_b_after_cropped_mismatch.jpg",
        "c_before": FIXTURE_DIR / "case_c_before_pothole.jpg",
        "c_after_blurry": FIXTURE_DIR / "case_c_after_blurry_no_exif.jpg",
    }

    _save_jpeg_with_exif(a_before_img, paths["a_before"], t_before, nanded_lat, nanded_lon)
    _save_jpeg_with_exif(a_after_img, paths["a_after"], t_after, nanded_near_lat, nanded_near_lon)

    # Case B: Crop center 60% of Case B's BEFORE photo with reversed time & 223 km GPS mismatch
    _save_jpeg_with_exif(b_before_img, paths["b_before"], t_before, nanded_lat, nanded_lon)
    w, h = b_before_img.size
    cropped = b_before_img.crop((int(w * 0.2), int(h * 0.2), int(w * 0.8), int(h * 0.8))).resize((640, 480))
    _save_jpeg_with_exif(cropped, paths["b_after_cropped"], t_before - timedelta(hours=2), far_lat, far_lon)

    # Case C: Blurry photo with NO EXIF timestamp or GPS metadata (should be NEEDS_MORE_EVIDENCE, NOT fraud)
    _save_jpeg_with_exif(c_before_img, paths["c_before"], t_before, nanded_lat, nanded_lon)
    blurry = c_after_img.filter(ImageFilter.GaussianBlur(radius=9))
    _save_jpeg_with_exif(blurry, paths["c_after_blurry"], None, None, None)

    return paths


def _store_and_scan(db, grievance_id: str, purpose: str, path: Path, user_id: int, role: str) -> Attachment:
    data = path.read_bytes()
    meta = validate_and_inspect_image(data)
    obj_key = store_private_object(data, meta["format"], subdir="quarantine")
    att = Attachment(
        attachment_id=f"ATT-DEMO-{uuid.uuid4().hex[:12]}",
        idempotency_key=f"demo-{uuid.uuid4().hex[:16]}",
        grievance_id=grievance_id,
        uploader_user_id=user_id,
        uploader_role=role,
        purpose=purpose,
        object_key=obj_key,
        validated_mime=meta["mime_type"],
        width=meta["width"],
        height=meta["height"],
        byte_size=meta["byte_size"],
        sha256=meta["sha256"],
        scan_status="QUARANTINED",
        repair_cycle=1,
    )
    db.add(att)
    db.commit()
    scan_and_sanitize_attachment(db, att.attachment_id)
    db.refresh(att)
    return att


def main():
    parser = argparse.ArgumentParser(description="Run Extension 04 demo verification check.")
    parser.add_argument("--no-ai", action="store_true", help="Skip Gemini Vision API call (deterministic checks only).")
    args = parser.parse_args()

    api_key_present = bool((os.getenv("GEMINI_API_KEY") or "").strip()) and not (
        (os.getenv("GEMINI_API_KEY") or "").lower().startswith(("paste_", "your_"))
    )
    use_ai = (not args.no_ai) and api_key_present
    print(f"Extension 04 DEMO CHECK | GEMINI_API_KEY configured: {api_key_present} | Using live Gemini Vision: {use_ai}")
    print(f"Fixtures folder: {FIXTURE_DIR}\n")

    paths = generate_fixtures()
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    tmp_media = tempfile.TemporaryDirectory(prefix="ext04_demo_media_")
    _media_mod._STORAGE_ROOT = Path(tmp_media.name)
    try:
        filed_at = datetime(2026, 12, 28, 9, 0, 0)

        cases = [
            (
                "CASE A — Plausible Repair",
                "GRV-DEMO-0001",
                "Large water-filled pothole on the main road near Ward 4 bus stand causing accidents.",
                paths["a_before"],
                paths["a_after"],
                "Asphalt pothole filled, compacted, and center road marking restored.",
                True,
            ),
            (
                "CASE B — Cropped / Mismatched Copy (Human Review Required)",
                "GRV-DEMO-0002",
                "Deep pothole on market lane near Ward 5 water tank.",
                paths["b_before"],
                paths["b_after_cropped"],
                "Submitted cropped image claiming repair complete.",
                False,
            ),
            (
                "CASE C — Blurry & Missing EXIF (Uncertain, NOT Fraud)",
                "GRV-DEMO-0003",
                "Damaged road patch near Ward 7 school junction.",
                paths["c_before"],
                paths["c_after_blurry"],
                "Quick photo taken in poor lighting without camera metadata.",
                False,
            ),
        ]

        for title, gid, text, b_path, a_path, officer_note, landmark_ok in cases:
            ticket = GrievanceTicket(
                grievance_id=gid,
                citizen_user_id=101,
                citizen_name="Demo Citizen",
                raw_text=text,
                masked_text=text,
                ai_summary=text,
                category_id="C001",
                department_id="D001",
                department="Public Works Department",
                taluka="Nanded",
                locality="Ward 4",
                priority="HIGH",
                status="IN_PROGRESS",
                created_at=filed_at,
                updated_at=filed_at,
            )
            db.add(ticket)
            db.commit()

            base_att = _store_and_scan(db, gid, "ISSUE", b_path, 101, "CITIZEN")
            after_att = _store_and_scan(db, gid, "AFTER", a_path, 201, "DUTY_OFFICER")

            result = verify_attachment_pair(
                db=db,
                ticket=ticket,
                baseline_att=base_att,
                after_att=after_att,
                work_note=officer_note,
                landmark_confirmed=landmark_ok,
                enable_ai=use_ai,
            )
            ev = EvidenceSubmission(
                evidence_id=f"EVD-DEMO-{uuid.uuid4().hex[:10]}",
                grievance_id=gid,
                submitted_by_user_id=201,
                repair_cycle=1,
                evidence_mode="before_after",
                baseline_attachment_id=base_att.attachment_id,
                after_attachment_id=after_att.attachment_id,
                work_note=officer_note,
                landmark_confirmed=landmark_ok,
                uncertainty_flags=result["uncertainty_flags"],
                review_decision="PENDING",
                ai_assessment_status=result["ai_assessment_status"],
                ai_evidence_ids=[base_att.attachment_id, after_att.attachment_id],
                ai_uncertainty=result["ai_uncertainty"],
                ai_model_version=result["ai_model_version"],
                ai_findings=result["ai_findings"],
            )
            db.add(ev)
            db.commit()

            print("=" * 72)
            print(title)
            print(f"Grievance: {gid} | Verdict: {result['verdict']} | Review: PENDING (human required)")
            print(f"AI Status: {result['ai_assessment_status']} | Model: {result['ai_model_version'] or 'none'}")
            print(f"Disclaimer: {result['disclaimer']}")
            print("Matched:   ", json.dumps([m["detail"] for m in result["matched"]], ensure_ascii=False))
            print("Suspicious:", json.dumps([s["detail"] for s in result["suspicious"]], ensure_ascii=False))
            print("Uncertain: ", json.dumps([u["detail"] for u in result["uncertain"]], ensure_ascii=False))
            print()
    finally:
        db.close()
        tmp_media.cleanup()


if __name__ == "__main__":
    main()
