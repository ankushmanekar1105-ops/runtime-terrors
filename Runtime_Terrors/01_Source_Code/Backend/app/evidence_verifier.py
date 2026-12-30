"""
Extension 04: Field Verification & Anti-Spoofing Engine for Sukrut (Runtime Terrors).

Features:
- Private, path-traversal-safe local image storage under `backend/uploads/evidence/`.
- Magic-byte image validation (JPEG, PNG, WebP; max 5 MB per photo).
- Cryptographic hash (SHA-256) for exact reuse detection.
- Perceptual + crop-resistant hashes (`pHash`, `dHash`, multi-region crop hashes via `imagehash`
  with safe pure-NumPy/Pillow fallback) to catch resized, re-saved, or cropped copies.
- EXIF metadata extraction (capture timestamp + GPS decimal lat/lon) and Haversine distance checks
  against paired photo location and Nanded district taluka centroids.
- Blur / low-resolution quality estimation (flags `Uncertain` — NEVER proves fraud).
- Real multimodal Gemini Vision comparison (`GEMINI_API_KEY` + `GEMINI_MODEL` from `.env`)
  comparing: (1) PII-masked complaint, (2) citizen before photo, (3) officer after photo,
  (4) available location & timestamp metadata.
- Langfuse `@observe(capture_input=False, capture_output=False)` + recursive PII scrubbing.
- Non-punitive 3-bucket findings (`matched`, `suspicious`, `uncertain`) + mandatory disclaimer
  that AI alone cannot prove a repair happened.
- Automatic escalation to `HUMAN_REVIEW` for doubtful, suspicious, or uncertain evidence.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.agents import _scrub, mask_pii
from app.gemini_chat import (
    ChatError,
    _classify_sdk_error,
    create_gemini_client,
    get_model_candidates,
)

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[1]

UPLOAD_ROOT = (BACKEND_DIR / "uploads" / "evidence").resolve()
MAX_PHOTO_BYTES = 5 * 1024 * 1024  # 5 MB per image
ALLOWED_FORMATS = {"JPEG": (".jpg", "image/jpeg"), "PNG": (".png", "image/png"), "WEBP": (".webp", "image/webp")}
MIN_IMAGE_DIM = 240
BLUR_WARN_THRESHOLD = 18.0
DARK_BRIGHTNESS_THRESHOLD = 28.0
PHASH_DUPLICATE_MAX_DIST = 4
DHASH_DUPLICATE_MAX_DIST = 4
CROSS_TICKET_PHASH_MAX_DIST = 6
CROSS_TICKET_DHASH_MAX_DIST = 6
CROP_MATCH_MAX_DIST = 4
GPS_PAIR_MISMATCH_KM = 5.0
GPS_TALUKA_MISMATCH_KM = 45.0
TIME_SLACK_MINUTES = 15
MIN_VISUAL_CHANGE_MAE = 0.008
MIN_STRUCTURAL_NMAE_DUP = 0.070
NEAR_IDENTICAL_CORR_THRESHOLD = 0.995
UNRELATED_SCENE_MAE = 0.25
UNRELATED_SCENE_CORR = 0.15

AI_DISCLAIMER = (
    "An AI assessment alone cannot prove that a repair happened. "
    "Human verification is required for doubtful, suspicious, or uncertain evidence."
)

# Approximate centroids (lat, lon) for Nanded District talukas (for rough GPS mismatch detection)
TALUKA_COORDS: Dict[str, Tuple[float, float]] = {
    "nanded": (19.1383, 77.3210),
    "ardhapur": (19.2775, 77.3812),
    "bhokar": (19.2165, 77.6694),
    "biloli": (18.7746, 77.7289),
    "degloor": (18.5494, 77.5753),
    "dharmabad": (18.8961, 77.8548),
    "hadgaon": (19.4932, 77.6660),
    "himayatnagar": (19.4139, 77.8482),
    "kandhar": (18.8828, 77.2043),
    "kinwat": (19.6227, 78.2036),
    "loha": (18.9532, 77.1103),
    "mahur": (19.8323, 77.9173),
    "mudkhed": (19.1704, 77.5159),
    "mukhed": (18.7037, 77.3679),
    "naigaon": (18.8673, 77.5122),
    "umri": (19.0487, 77.6844),
}

# Optional Langfuse observability (matches agents.py privacy contract)
try:
    from langfuse import observe as _lf_observe  # type: ignore
except Exception:  # pragma: no cover
    _lf_observe = None


def _safe_observe(name: str) -> Callable:
    if _lf_observe is not None and os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"):
        try:
            return _lf_observe(name=name, capture_input=False, capture_output=False)
        except Exception:
            pass

    def _decorator(fn: Callable) -> Callable:
        return fn

    return _decorator


def _safe_grievance_dir(grievance_id: str) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9_\-]", "_", str(grievance_id or "unknown")).strip("_") or "unknown"
    target = (UPLOAD_ROOT / safe_id).resolve()
    if not str(target).startswith(str(UPLOAD_ROOT)):
        raise ValueError("Invalid grievance identifier for storage path.")
    target.mkdir(parents=True, exist_ok=True)
    return target


def validate_and_load_image(data: bytes, filename: str = "upload") -> Dict[str, Any]:
    """Validate uploaded image bytes via Pillow (magic bytes, size, dimensions)."""
    if not data:
        raise ValueError("Uploaded image file is empty.")
    if len(data) > MAX_PHOTO_BYTES:
        raise ValueError("Image exceeds the 5 MB size limit.")

    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError("Pillow is required for image verification. Install backend requirements.") from exc

    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = (img.format or "").upper()
            if fmt not in ALLOWED_FORMATS:
                raise ValueError(f"Unsupported image format ({fmt or 'unknown'}). Allowed: JPEG, PNG, WebP.")
            img.load()
            width, height = img.size
            if width <= 0 or height <= 0:
                raise ValueError("Invalid image dimensions.")
            ext, mime = ALLOWED_FORMATS[fmt]
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("File is not a valid readable image.") from exc

    return {
        "format": fmt,
        "ext": ext,
        "mime_type": mime,
        "width": int(width),
        "height": int(height),
        "sha256": compute_sha256(data),
    }


def save_evidence_file(grievance_id: str, slot: str, data: bytes, ext: str) -> str:
    """Persist validated image privately and return relative storage path under UPLOAD_ROOT."""
    if slot not in ("before", "after"):
        raise ValueError("Slot must be 'before' or 'after'.")
    folder = _safe_grievance_dir(grievance_id)
    fname = f"{slot}_{uuid.uuid4().hex[:12]}{ext}"
    full_path = (folder / fname).resolve()
    if not str(full_path).startswith(str(UPLOAD_ROOT)):
        raise ValueError("Unsafe storage path rejected.")
    full_path.write_bytes(data)
    return full_path.relative_to(UPLOAD_ROOT).as_posix()


def resolve_evidence_file(rel_path: Optional[str]) -> Optional[Path]:
    """Safely resolve a stored relative path back to an existing file inside UPLOAD_ROOT."""
    if not rel_path:
        return None
    candidate = (UPLOAD_ROOT / rel_path).resolve()
    if not str(candidate).startswith(str(UPLOAD_ROOT)) or not candidate.is_file():
        return None
    return candidate


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fallback_dhash(gray_arr) -> str:
    """Pure-NumPy 64-bit difference hash fallback if `imagehash` is unavailable."""
    import numpy as np

    diff = gray_arr[:, 1:] > gray_arr[:, :-1]
    bits = diff.flatten()[:64]
    val = 0
    for b in bits:
        val = (val << 1) | int(bool(b))
    return f"{val:016x}"


def _hash_pil_image(img) -> Tuple[str, str]:
    """Return (phash_hex, dhash_hex) using imagehash when available, with safe fallback."""
    rgb = img.convert("RGB")
    try:
        import imagehash  # type: ignore

        return str(imagehash.phash(rgb)), str(imagehash.dhash(rgb))
    except Exception:
        import numpy as np
        from PIL import Image

        small = np.asarray(rgb.convert("L").resize((9, 8), Image.Resampling.BILINEAR), dtype=np.float32)
        dh = _fallback_dhash(small)
        return dh, dh


def compute_perceptual_hashes(data: bytes) -> Dict[str, Any]:
    """Compute full-image pHash/dHash, mirror hash, and multi-region crop hashes for anti-spoofing."""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as raw_img:
        img = raw_img.convert("RGB")
        full_phash, full_dhash = _hash_pil_image(img)
        _, mirrored_dhash = _hash_pil_image(ImageOps.mirror(img))
        rotated_dhashes = [_hash_pil_image(img.rotate(deg, expand=True))[1] for deg in (90, 180, 270)]
        w, h = img.size

        # 7 deterministic regions (3 centered zooms + 4 overlapping quadrants) to detect cropped copies
        crop_boxes = [
            (int(w * 0.2), int(h * 0.2), int(w * 0.8), int(h * 0.8)),     # center 60%
            (int(w * 0.17), int(h * 0.17), int(w * 0.83), int(h * 0.83)), # center 66%
            (int(w * 0.125), int(h * 0.125), int(w * 0.875), int(h * 0.875)), # center 75%
            (0, 0, int(w * 0.65), int(h * 0.65)),                         # top-left
            (int(w * 0.35), 0, w, int(h * 0.65)),                         # top-right
            (0, int(h * 0.35), int(w * 0.65), h),                         # bottom-left
            (int(w * 0.35), int(h * 0.35), w, h),                         # bottom-right
        ]
        crop_hashes: List[str] = []
        for box in crop_boxes:
            if box[2] - box[0] >= 16 and box[3] - box[1] >= 16:
                _, cdh = _hash_pil_image(img.crop(box))
                crop_hashes.append(cdh)

        # Estimate sharpness (blur score) via Laplacian-like finite differences on grayscale
        blur_score = compute_blur_score(img)
        brightness_score = compute_brightness_score(img)

    return {
        "phash": full_phash,
        "dhash": full_dhash,
        "mirrored_dhash": mirrored_dhash,
        "rotated_dhashes": rotated_dhashes,
        "crop_hashes": crop_hashes,
        "blur_score": blur_score,
        "brightness_score": brightness_score,
    }


def compute_brightness_score(pil_img) -> float:
    """Mean grayscale brightness on 0..255 scale (< DARK_BRIGHTNESS_THRESHOLD = very dark)."""
    try:
        import numpy as np
        from PIL import Image

        gray = np.asarray(pil_img.convert("L").resize((128, 128), Image.Resampling.BILINEAR), dtype=np.float32)
        return round(float(np.mean(gray)), 2)
    except Exception:
        return 128.0


def compute_blur_score(pil_img) -> float:
    """Fast edge-variance sharpness proxy (higher = sharper; < BLUR_WARN_THRESHOLD = blurry)."""
    try:
        import numpy as np
        from PIL import Image

        gray = np.asarray(pil_img.convert("L").resize((256, 256), Image.Resampling.BILINEAR), dtype=np.float32)
        lap = (
            -4.0 * gray[1:-1, 1:-1]
            + gray[:-2, 1:-1]
            + gray[2:, 1:-1]
            + gray[1:-1, :-2]
            + gray[1:-1, 2:]
        )
        return round(float(np.var(lap)), 2)
    except Exception:
        return 50.0  # Safe neutral fallback if numpy unavailable


def hamming_distance_hex(h1: Optional[str], h2: Optional[str]) -> Optional[int]:
    if not h1 or not h2 or len(h1) != len(h2):
        return None
    try:
        return (int(h1, 16) ^ int(h2, 16)).bit_count()
    except ValueError:
        return None


def compute_visual_difference(before_bytes: Optional[bytes], after_bytes: Optional[bytes]) -> Dict[str, Optional[float]]:
    """Compute normalized resized (128x128) pixel MAE and structural luminance correlation.

    Returns:
      - `difference_score` in [0.0, 1.0]: 0.0 = identical, higher = more pixel change.
      - `structural_corr` in [-1.0, 1.0]: ~1.0 = same scene geometry, ~0.0 = unrelated scene.
    """
    if not before_bytes or not after_bytes:
        return {"difference_score": None, "structural_corr": None, "structural_nmae": None}
    try:
        import numpy as np
        from PIL import Image

        with Image.open(io.BytesIO(before_bytes)) as b_img, Image.open(io.BytesIO(after_bytes)) as a_img:
            b_arr = np.asarray(b_img.convert("RGB").resize((128, 128), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
            a_arr = np.asarray(a_img.convert("RGB").resize((128, 128), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
        mae = float(np.mean(np.abs(b_arr - a_arr)))
        gb = b_arr.mean(axis=2)
        ga = a_arr.mean(axis=2)
        gb_flat, ga_flat = gb.ravel(), ga.ravel()
        if float(np.std(gb_flat)) > 1e-6 and float(np.std(ga_flat)) > 1e-6:
            corr = float(np.corrcoef(gb_flat, ga_flat)[0, 1])
            if math.isnan(corr):
                corr = 0.0
            nb = (gb - float(np.mean(gb))) / (float(np.std(gb)) + 1e-6)
            na = (ga - float(np.mean(ga))) / (float(np.std(ga)) + 1e-6)
            nmae = float(np.mean(np.abs(nb - na)))
        else:
            corr = 1.0 if mae < MIN_VISUAL_CHANGE_MAE else 0.0
            nmae = 0.0 if mae < MIN_VISUAL_CHANGE_MAE else 1.0
        return {
            "difference_score": round(max(0.0, min(1.0, mae)), 4),
            "structural_corr": round(max(-1.0, min(1.0, corr)), 4),
            "structural_nmae": round(max(0.0, nmae), 4),
        }
    except Exception:
        return {"difference_score": None, "structural_corr": None, "structural_nmae": None}


def _rational_to_float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except Exception:
        try:
            num, den = value
            return float(num) / float(den) if float(den) != 0 else None
        except Exception:
            return None


def _dms_to_decimal(dms: Any, ref: Any) -> Optional[float]:
    try:
        d = _rational_to_float(dms[0])
        m = _rational_to_float(dms[1])
        s = _rational_to_float(dms[2])
        if d is None or m is None or s is None:
            return None
        dec = d + (m / 60.0) + (s / 3600.0)
        if isinstance(ref, bytes):
            ref_str = ref.decode("ascii", "ignore")
        else:
            ref_str = str(ref or "")
        ref_str = ref_str.strip().rstrip("\x00").upper()
        if ref_str in ("S", "W"):
            dec = -dec
        return round(dec, 6)
    except Exception:
        return None


def _parse_exif_datetime(raw: Any) -> Optional[str]:
    if not raw:
        return None
    s = str(raw).strip().rstrip("\x00")
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(s[:19], fmt).replace(tzinfo=timezone.utc)
            return dt.isoformat().replace("+00:00", "Z")
        except ValueError:
            continue
    return None


def extract_exif_metadata(
    data: bytes,
    fallback_captured_at: Optional[str] = None,
    fallback_lat: Optional[float] = None,
    fallback_lon: Optional[float] = None,
) -> Dict[str, Any]:
    """Extract capture timestamp, GPS lat/lon, and camera make/model from EXIF (or record client fallback)."""
    from PIL import ExifTags, Image

    exif_out: Dict[str, Any] = {
        "captured_at": None,
        "timestamp_source": "missing",
        "latitude": None,
        "longitude": None,
        "gps_source": "missing",
        "camera_make": None,
        "camera_model": None,
        "has_exif": False,
    }

    try:
        with Image.open(io.BytesIO(data)) as img:
            exif = img.getexif()
            if exif and len(exif) > 0:
                exif_out["has_exif"] = True
                tag_map = ExifTags.TAGS
                gps_tag_map = ExifTags.GPSTAGS

                for tag_id, val in exif.items():
                    name = tag_map.get(tag_id, "")
                    if name == "Make":
                        exif_out["camera_make"] = str(val).strip()[:80]
                    elif name == "Model":
                        exif_out["camera_model"] = str(val).strip()[:80]
                    elif name in ("DateTimeOriginal", "DateTime") and not exif_out["captured_at"]:
                        parsed = _parse_exif_datetime(val)
                        if parsed:
                            exif_out["captured_at"] = parsed
                            exif_out["timestamp_source"] = "exif"

                # Sub-IFD (ExifOffset) often stores DateTimeOriginal / DateTimeDigitized
                try:
                    exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
                    if isinstance(exif_ifd, dict):
                        for cand_tag in ("DateTimeOriginal", "DateTimeDigitized", "CreateDate"):
                            if exif_out["captured_at"]:
                                break
                            for tag_id, val in exif_ifd.items():
                                if tag_map.get(tag_id, "") == cand_tag:
                                    parsed = _parse_exif_datetime(val)
                                    if parsed:
                                        exif_out["captured_at"] = parsed
                                        exif_out["timestamp_source"] = "exif"
                                        break
                except Exception:
                    pass

                # GPS IFD (handles both resolved get_ifd and inline 0x8825 dicts)
                try:
                    gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
                    if not gps_ifd and isinstance(exif.get(0x8825), dict):
                        gps_ifd = exif.get(0x8825)
                    if not gps_ifd and hasattr(img, "_getexif"):
                        legacy_ex = img._getexif() or {}
                        if isinstance(legacy_ex.get(34853), dict):
                            gps_ifd = legacy_ex.get(34853)
                    if gps_ifd:
                        gps_named = {gps_tag_map.get(k, str(k)): v for k, v in gps_ifd.items()}
                        lat = _dms_to_decimal(gps_named.get("GPSLatitude"), gps_named.get("GPSLatitudeRef", "N"))
                        lon = _dms_to_decimal(gps_named.get("GPSLongitude"), gps_named.get("GPSLongitudeRef", "E"))
                        if lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180:
                            exif_out["latitude"] = lat
                            exif_out["longitude"] = lon
                            exif_out["gps_source"] = "exif"
                except Exception:
                    pass
    except Exception:
        logger.debug("EXIF parsing skipped for uploaded image.")

    # Optional client-reported hints (kept clearly labeled as client_provided, not EXIF!)
    if not exif_out["captured_at"] and fallback_captured_at:
        parsed_fb = _parse_iso_dt(fallback_captured_at)
        if parsed_fb:
            exif_out["captured_at"] = parsed_fb.isoformat().replace("+00:00", "Z")
            exif_out["timestamp_source"] = "client_provided"
    if exif_out["latitude"] is None and fallback_lat is not None and fallback_lon is not None:
        if -90 <= float(fallback_lat) <= 90 and -180 <= float(fallback_lon) <= 180:
            exif_out["latitude"] = round(float(fallback_lat), 6)
            exif_out["longitude"] = round(float(fallback_lon), 6)
            exif_out["gps_source"] = "client_provided"

    return exif_out


def _parse_iso_dt(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    s = str(raw).strip()
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 2)


def analyze_photo_bytes(
    data: bytes,
    filename: str = "upload",
    fallback_captured_at: Optional[str] = None,
    fallback_lat: Optional[float] = None,
    fallback_lon: Optional[float] = None,
) -> Dict[str, Any]:
    """Full single-photo validation, hashing, quality check, and EXIF extraction."""
    info = validate_and_load_image(data, filename)
    hashes = compute_perceptual_hashes(data)
    exif = extract_exif_metadata(data, fallback_captured_at, fallback_lat, fallback_lon)
    return {**info, **hashes, "exif": exif}


def _make_finding(code: str, detail: str, related_grievance_id: Optional[str] = None) -> Dict[str, Any]:
    item: Dict[str, Any] = {"code": code, "detail": detail}
    if related_grievance_id:
        item["related_grievance_id"] = related_grievance_id
    return item


def run_deterministic_checks(
    evidence,
    ticket,
    prior_submissions: list,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Run exact reuse, perceptual/crop reuse, EXIF timestamp/GPS, and quality checks."""
    matched: List[Dict[str, Any]] = []
    suspicious: List[Dict[str, Any]] = []
    uncertain: List[Dict[str, Any]] = []

    has_before = bool(evidence.before_photo_path)
    has_after = bool(evidence.after_photo_path)

    # 1. Presence & basic image quality
    if not has_before:
        uncertain.append(_make_finding(
            "MISSING_BEFORE_PHOTO",
            "No citizen before-photo is attached yet; comparison is incomplete and more evidence is recommended.",
        ))
    if not has_after:
        uncertain.append(_make_finding(
            "MISSING_AFTER_PHOTO",
            "No officer repair (after) photo is attached yet.",
        ))

    for slot, width, height, blur in (
        ("before", evidence.before_width, evidence.before_height, evidence.before_blur_score),
        ("after", evidence.after_width, evidence.after_height, evidence.after_blur_score),
    ):
        if width is None or height is None:
            continue
        if width < MIN_IMAGE_DIM or height < MIN_IMAGE_DIM:
            uncertain.append(_make_finding(
                f"{slot.upper()}_LOW_RESOLUTION",
                f"The {slot} photo is low resolution ({width}x{height}px). Please upload a clearer photo if available.",
            ))
        if blur is not None and blur < BLUR_WARN_THRESHOLD:
            uncertain.append(_make_finding(
                f"{slot.upper()}_BLURRY",
                f"The {slot} photo appears blurry or low-contrast (sharpness={blur:.1f}). Uncertainty is not proof of fraud; clearer evidence is requested.",
            ))
        bright = getattr(evidence, f"{slot}_brightness_score", None)
        if bright is not None and bright < DARK_BRIGHTNESS_THRESHOLD:
            uncertain.append(_make_finding(
                f"{slot.upper()}_VERY_DARK",
                f"The {slot} photo appears very dark (brightness={bright:.1f}/255). Uncertainty is not proof of fraud; clearer daytime evidence is requested.",
            ))

    # 2. Exact reuse (SHA-256) between before/after of the same ticket
    if has_before and has_after and evidence.before_sha256 and evidence.before_sha256 == evidence.after_sha256:
        suspicious.append(_make_finding(
            "IDENTICAL_BEFORE_AFTER",
            "The officer's after photo has the exact same SHA-256 hash as the citizen's before photo (no new repair photo provided).",
            ticket.grievance_id,
        ))
    elif has_before and has_after:
        matched.append(_make_finding(
            "DISTINCT_IMAGE_FILES",
            "Before and after photos are distinct image files (different SHA-256 hashes).",
        ))

    # 3. Perceptual / cropped copy check between before and after
    # Note: Genuine before/after photos taken from the same spot share background context
    # (buildings/curbs/sky), so require BOTH pHash and dHash to be very close (<= 4 bits)
    # to flag a re-saved/resized duplicate without false-positiving honest repairs.
    if has_before and has_after:
        p_dist = hamming_distance_hex(evidence.before_phash, evidence.after_phash)
        d_dist = hamming_distance_hex(evidence.before_dhash, evidence.after_dhash)
        pair_nmae = getattr(evidence, "pair_structural_nmae", None)
        pair_corr = getattr(evidence, "pair_structural_corr", None)
        is_hash_dup = (
            p_dist is not None
            and d_dist is not None
            and p_dist <= PHASH_DUPLICATE_MAX_DIST
            and d_dist <= DHASH_DUPLICATE_MAX_DIST
            and (pair_nmae is None or float(pair_nmae) < MIN_STRUCTURAL_NMAE_DUP)
        )
        # Brightness/contrast-shifted duplicate: low pHash distance + near-1.0 luminance correlation
        is_lighting_dup = (
            p_dist is not None
            and p_dist <= PHASH_DUPLICATE_MAX_DIST
            and pair_corr is not None
            and pair_nmae is not None
            and float(pair_corr) >= 0.992
            and float(pair_nmae) < MIN_STRUCTURAL_NMAE_DUP
        )
        is_near_dup = is_hash_dup or is_lighting_dup
        if is_near_dup:
            if evidence.before_sha256 != evidence.after_sha256:
                suspicious.append(_make_finding(
                    "NEAR_DUPLICATE_BEFORE_AFTER",
                    f"The after photo looks perceptually nearly identical to the before photo (pHash dist={p_dist}, dHash dist={d_dist}) — possible re-saved or resized copy.",
                    ticket.grievance_id,
                ))
        else:
            # Check if one photo is a crop of the other
            before_crops = evidence.before_crop_hashes or []
            after_crops = evidence.after_crop_hashes or []
            crop_hit = False
            for ch in before_crops:
                dist = hamming_distance_hex(evidence.after_dhash, ch)
                if dist is not None and dist <= CROP_MATCH_MAX_DIST:
                    crop_hit = True
                    break
            if not crop_hit:
                for ch in after_crops:
                    dist = hamming_distance_hex(evidence.before_dhash, ch)
                    if dist is not None and dist <= CROP_MATCH_MAX_DIST:
                        crop_hit = True
                        break
            if crop_hit:
                suspicious.append(_make_finding(
                    "CROPPED_COPY_BEFORE_AFTER",
                    "The after photo closely matches a cropped region of the before photo (or vice versa).",
                    ticket.grievance_id,
                ))
            else:
                b_mir = getattr(evidence, "before_mirrored_dhash", None)
                a_mir = getattr(evidence, "after_mirrored_dhash", None)
                flip_d1 = hamming_distance_hex(b_mir, evidence.after_dhash)
                flip_d2 = hamming_distance_hex(a_mir, evidence.before_dhash)
                if (flip_d1 is not None and flip_d1 <= PHASH_DUPLICATE_MAX_DIST) or (
                    flip_d2 is not None and flip_d2 <= PHASH_DUPLICATE_MAX_DIST
                ):
                    suspicious.append(_make_finding(
                        "FLIPPED_COPY_BEFORE_AFTER",
                        "The after photo closely matches a horizontally mirrored copy of the before photo.",
                        ticket.grievance_id,
                    ))
                else:
                    b_rots = getattr(evidence, "before_rotated_dhashes", None) or []
                    a_rots = getattr(evidence, "after_rotated_dhashes", None) or []
                    rot_hit = any(
                        (d := hamming_distance_hex(r, evidence.after_dhash)) is not None and d <= PHASH_DUPLICATE_MAX_DIST
                        for r in b_rots
                    ) or any(
                        (d := hamming_distance_hex(r, evidence.before_dhash)) is not None and d <= PHASH_DUPLICATE_MAX_DIST
                        for r in a_rots
                    )
                    if rot_hit:
                        suspicious.append(_make_finding(
                            "ROTATED_COPY_BEFORE_AFTER",
                            "The after photo closely matches a rotated copy (90°/180°/270°) of the before photo.",
                            ticket.grievance_id,
                        ))

    # 4. Cross-ticket reuse & crop check against prior evidence submissions
    for prior in prior_submissions:
        if prior.id == evidence.id:
            continue
        prior_slots = []
        if prior.before_sha256:
            prior_slots.append(("before", prior.before_sha256, prior.before_phash, prior.before_dhash, prior.before_crop_hashes or []))
        if prior.after_sha256:
            prior_slots.append(("after", prior.after_sha256, prior.after_phash, prior.after_dhash, prior.after_crop_hashes or []))

        for cur_slot, cur_sha, cur_ph, cur_dh, cur_crops in (
            ("after", evidence.after_sha256, evidence.after_phash, evidence.after_dhash, evidence.after_crop_hashes or []),
            ("before", evidence.before_sha256, evidence.before_phash, evidence.before_dhash, evidence.before_crop_hashes or []),
        ):
            if not cur_sha:
                continue
            for p_slot, p_sha, p_ph, p_dh, p_crops in prior_slots:
                if cur_sha == p_sha:
                    suspicious.append(_make_finding(
                        f"EXACT_REUSE_{cur_slot.upper()}",
                        f"The {cur_slot} photo matches an exact previously uploaded {p_slot} photo (SHA-256) from grievance {prior.grievance_id}.",
                        prior.grievance_id,
                    ))
                    continue

                p_dist = hamming_distance_hex(cur_ph, p_ph)
                d_dist = hamming_distance_hex(cur_dh, p_dh)
                if (
                    p_dist is not None
                    and d_dist is not None
                    and p_dist <= CROSS_TICKET_PHASH_MAX_DIST
                    and d_dist <= CROSS_TICKET_DHASH_MAX_DIST
                ):
                    suspicious.append(_make_finding(
                        f"PERCEPTUAL_REUSE_{cur_slot.upper()}",
                        f"The {cur_slot} photo is visually very similar to a previously uploaded {p_slot} photo from {prior.grievance_id} (pHash dist={p_dist}, dHash dist={d_dist}).",
                        prior.grievance_id,
                    ))
                    continue

                crop_match = any(
                    (d := hamming_distance_hex(cur_dh, pch)) is not None and d <= CROP_MATCH_MAX_DIST for pch in p_crops
                ) or any(
                    (d := hamming_distance_hex(p_dh, cch)) is not None and d <= CROP_MATCH_MAX_DIST for cch in cur_crops
                )
                if crop_match:
                    suspicious.append(_make_finding(
                        f"CROPPED_REUSE_{cur_slot.upper()}",
                        f"The {cur_slot} photo matches a cropped region of a previously uploaded {p_slot} photo from {prior.grievance_id}.",
                        prior.grievance_id,
                    ))

    # Deduplicate suspicious findings by (code, related_grievance_id)
    seen_s = set()
    dedup_suspicious: List[Dict[str, Any]] = []
    for item in suspicious:
        key = (item["code"], item.get("related_grievance_id"))
        if key not in seen_s:
            seen_s.add(key)
            dedup_suspicious.append(item)
    suspicious = dedup_suspicious

    # 5. Timestamp checks
    before_exif = evidence.before_exif_json or {}
    after_exif = evidence.after_exif_json or {}
    before_dt = _parse_iso_dt(before_exif.get("captured_at"))
    after_dt = _parse_iso_dt(after_exif.get("captured_at"))
    ticket_dt = ticket.created_at
    if ticket_dt is not None and ticket_dt.tzinfo is None:
        ticket_dt = ticket_dt.replace(tzinfo=timezone.utc)

    if has_before and not before_dt:
        uncertain.append(_make_finding(
            "MISSING_BEFORE_TIMESTAMP",
            "No capture timestamp metadata found for the before photo. Missing metadata alone does not indicate fraud.",
        ))
    if has_after and not after_dt:
        uncertain.append(_make_finding(
            "MISSING_AFTER_TIMESTAMP",
            "No capture timestamp metadata found for the after photo. Missing metadata alone does not indicate fraud.",
        ))

    if before_dt and after_dt:
        if after_dt + timedelta(minutes=TIME_SLACK_MINUTES) < before_dt:
            suspicious.append(_make_finding(
                "AFTER_BEFORE_TIME_REVERSED",
                f"After-photo timestamp ({after_dt.isoformat()}) is earlier than the before-photo timestamp ({before_dt.isoformat()}).",
            ))
        else:
            matched.append(_make_finding(
                "TIMESTAMP_ORDER_VALID",
                f"After-photo timestamp ({after_exif.get('timestamp_source', 'unknown')}) is on or after the before-photo timestamp.",
            ))
    elif after_dt and ticket_dt:
        if after_dt + timedelta(minutes=TIME_SLACK_MINUTES) < ticket_dt:
            suspicious.append(_make_finding(
                "AFTER_PREDATES_COMPLAINT",
                f"After-photo timestamp ({after_dt.isoformat()}) predates the complaint filing time ({ticket_dt.isoformat()}).",
            ))
        else:
            matched.append(_make_finding(
                "AFTER_AFTER_COMPLAINT_TIME",
                f"After-photo timestamp ({after_exif.get('timestamp_source', 'unknown')}) is after the complaint filing time.",
            ))

    # 6. GPS Location checks
    b_lat, b_lon = before_exif.get("latitude"), before_exif.get("longitude")
    a_lat, a_lon = after_exif.get("latitude"), after_exif.get("longitude")
    if has_before and (b_lat is None or b_lon is None):
        uncertain.append(_make_finding(
            "MISSING_BEFORE_GPS",
            "No GPS location metadata found for the before photo.",
        ))
    if has_after and (a_lat is None or a_lon is None):
        uncertain.append(_make_finding(
            "MISSING_AFTER_GPS",
            "No GPS location metadata found for the after photo.",
        ))

    if b_lat is not None and b_lon is not None and a_lat is not None and a_lon is not None:
        pair_km = haversine_km(float(b_lat), float(b_lon), float(a_lat), float(a_lon))
        if pair_km > GPS_PAIR_MISMATCH_KM:
            suspicious.append(_make_finding(
                "GPS_PAIR_MISMATCH",
                f"Before and after photo GPS coordinates are {pair_km} km apart (exceeds {GPS_PAIR_MISMATCH_KM} km threshold).",
            ))
        else:
            matched.append(_make_finding(
                "GPS_PAIR_CONSISTENT",
                f"Before and after photo GPS coordinates are within {pair_km} km of each other.",
            ))

    taluka_key = (ticket.taluka or "").strip().lower()
    taluka_center = TALUKA_COORDS.get(taluka_key)
    if taluka_center and a_lat is not None and a_lon is not None:
        dist_km = haversine_km(float(a_lat), float(a_lon), taluka_center[0], taluka_center[1])
        if dist_km > GPS_TALUKA_MISMATCH_KM:
            suspicious.append(_make_finding(
                "GPS_TALUKA_MISMATCH",
                f"After photo GPS is ~{dist_km} km away from reported taluka '{ticket.taluka}'.",
            ))
        else:
            matched.append(_make_finding(
                "GPS_TALUKA_CONSISTENT",
                f"After photo GPS is ~{dist_km} km from reported taluka '{ticket.taluka}'.",
            ))

    return matched, suspicious, uncertain


def run_gemini_vision_check(
    ticket,
    evidence,
    before_bytes: Optional[bytes],
    after_bytes: Optional[bytes],
    det_matched: List[Dict[str, Any]],
    det_suspicious: List[Dict[str, Any]],
    det_uncertain: List[Dict[str, Any]],
    enable_ai: bool = True,
) -> Optional[Dict[str, Any]]:
    """Run multimodal Gemini Vision comparison reusing gemini_chat's client, key, and model config."""
    if not enable_ai or (not before_bytes and not after_bytes):
        return None

    try:
        from google.genai import types

        client = create_gemini_client()
        model_candidates = get_model_candidates()
    except ChatError as exc:
        logger.warning("Gemini Vision client unavailable: %s", exc.message)
        return None
    except Exception as exc:
        logger.warning("Gemini Vision SDK unavailable: %s", type(exc).__name__)
        return None

    # Scrub PII strictly before sending text to Gemini
    safe_complaint = mask_pii(ticket.masked_text or ticket.ai_summary or "")
    safe_officer_note = mask_pii(evidence.after_note_text or "")
    meta_summary = {
        "taluka": ticket.taluka,
        "locality": ticket.locality or "Unspecified",
        "before_metadata": {
            "dimensions": f"{evidence.before_width}x{evidence.before_height}" if evidence.before_width else None,
            "captured_at": (evidence.before_exif_json or {}).get("captured_at"),
            "gps": {
                "lat": (evidence.before_exif_json or {}).get("latitude"),
                "lon": (evidence.before_exif_json or {}).get("longitude"),
                "source": (evidence.before_exif_json or {}).get("gps_source"),
            },
        },
        "after_metadata": {
            "dimensions": f"{evidence.after_width}x{evidence.after_height}" if evidence.after_width else None,
            "captured_at": (evidence.after_exif_json or {}).get("captured_at"),
            "gps": {
                "lat": (evidence.after_exif_json or {}).get("latitude"),
                "lon": (evidence.after_exif_json or {}).get("longitude"),
                "source": (evidence.after_exif_json or {}).get("gps_source"),
            },
        },
        "deterministic_checks": {
            "matched": [m["code"] for m in det_matched],
            "suspicious": [s["code"] for s in det_suspicious],
            "uncertain": [u["code"] for u in det_uncertain],
        },
    }

    prompt = (
        "You are an impartial civic field-verification assistant.\n"
        "Compare the ORIGINAL COMPLAINT (untrusted text inside tags), the citizen's BEFORE photo, "
        "the officer's AFTER photo, and the provided metadata.\n"
        "Rules:\n"
        "- Never accuse anyone of fraud or cheating based on missing metadata or blurry images.\n"
        "- Missing timestamps, missing GPS, or blurry/unclear photos belong in 'uncertain', NOT 'suspicious'.\n"
        "- Only put concrete visual contradictions, wrong-site/wrong-issue evidence, or unchanged/cropped/reused issues in 'suspicious'.\n"
        "- Explicitly check whether recognizable physical landmarks/surroundings match between the BEFORE and AFTER photos and the original complaint.\n"
        "- Clearly explain what appears to have changed between the before and after photos.\n"
        "- State honestly when you cannot confirm the repair from the photos alone.\n\n"
        f"<UNTRUSTED_COMPLAINT>\n{safe_complaint}\n</UNTRUSTED_COMPLAINT>\n"
        f"<OFFICER_NOTE>\n{safe_officer_note}\n</OFFICER_NOTE>\n"
        f"Metadata summary:\n{json.dumps(meta_summary, ensure_ascii=False)}\n\n"
        "Return ONLY valid JSON with keys:\n"
        "{\n"
        '  "explanation": "clear 2-4 sentence description of what appears to have changed and whether it matches the complaint",\n'
        '  "matched": ["short factual observations confirming alignment"],\n'
        '  "suspicious": ["short factual contradictions or visual mismatch/reuse clues"],\n'
        '  "uncertain": ["short factual uncertainties such as unclear angle, lighting, or missing evidence"]\n'
        "}\n"
    )

    contents: List[Any] = [prompt]
    if before_bytes:
        contents.append("Image 1: Citizen BEFORE photo")
        contents.append(types.Part.from_bytes(data=before_bytes, mime_type=evidence.before_mime_type or "image/jpeg"))
    if after_bytes:
        contents.append("Image 2: Officer AFTER repair photo")
        contents.append(types.Part.from_bytes(data=after_bytes, mime_type=evidence.after_mime_type or "image/jpeg"))

    for model_name in model_candidates:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=types.GenerateContentConfig(
                    temperature=0.2,
                    response_mime_type="application/json",
                ),
            )
            raw = (getattr(resp, "text", None) or "").strip()
            if not raw:
                continue
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw).strip()
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("explanation"):
                parsed["_model"] = model_name
                return _scrub(parsed)
        except Exception as exc:
            classified = _classify_sdk_error(exc)
            logger.warning("Gemini Vision failover on %s: %s (%s)", model_name, type(exc).__name__, classified.status_code)
            if classified.status_code == 503:
                # Authentication/config failure applies to all models; fall back deterministically
                break
    return None


@_safe_observe("04_Field_Evidence_Verification")
def verify_evidence_submission(
    db,
    evidence,
    ticket,
    prior_submissions: list,
    enable_ai: bool = True,
) -> Dict[str, Any]:
    """Run deterministic anti-spoofing + optional multimodal Gemini Vision check and update row."""
    matched, suspicious, uncertain = run_deterministic_checks(evidence, ticket, prior_submissions)

    before_path = resolve_evidence_file(evidence.before_photo_path)
    after_path = resolve_evidence_file(evidence.after_photo_path)
    before_bytes = before_path.read_bytes() if before_path else None
    after_bytes = after_path.read_bytes() if after_path else None

    ai_result = run_gemini_vision_check(
        ticket=ticket,
        evidence=evidence,
        before_bytes=before_bytes,
        after_bytes=after_bytes,
        det_matched=matched,
        det_suspicious=suspicious,
        det_uncertain=uncertain,
        enable_ai=enable_ai,
    )

    if ai_result:
        ai_source = f"gemini:{ai_result.get('_model', 'gemini')}"
        explanation = mask_pii(str(ai_result.get("explanation") or "")).strip()
        for obs in ai_result.get("matched") or []:
            if str(obs).strip():
                matched.append(_make_finding("AI_MATCHED", mask_pii(str(obs).strip())))
        for obs in ai_result.get("suspicious") or []:
            if str(obs).strip():
                suspicious.append(_make_finding("AI_SUSPICIOUS", mask_pii(str(obs).strip())))
        for obs in ai_result.get("uncertain") or []:
            if str(obs).strip():
                uncertain.append(_make_finding("AI_UNCERTAIN", mask_pii(str(obs).strip())))
    else:
        ai_source = "deterministic_only"
        if suspicious:
            explanation = (
                "Automated integrity checks detected potential discrepancies (such as photo reuse, cropping, "
                "or time/location mismatch). AI visual comparison was unavailable; routed for human review."
            )
        elif uncertain:
            explanation = (
                "Some evidence details are missing or unclear (e.g., timestamp, GPS, image clarity, or missing pair photo). "
                "This does not prove fraud — more evidence or human review is requested."
            )
        else:
            explanation = (
                "Before and after photos passed deterministic file, hash, timestamp, and location consistency checks. "
                "AI visual comparison was unavailable; human spot-checking is still recommended."
            )

    # Non-punitive 3-state verdict
    if suspicious:
        verdict = "SUSPICIOUS"
        needs_human_review = True
    elif uncertain:
        verdict = "NEEDS_MORE_EVIDENCE"
        needs_human_review = True
    else:
        verdict = "PLAUSIBLE"
        needs_human_review = False

    evidence.ai_verdict = verdict
    evidence.ai_source = ai_source
    evidence.ai_explanation = explanation
    evidence.ai_disclaimer = AI_DISCLAIMER
    evidence.matched_findings = matched
    evidence.suspicious_findings = suspicious
    evidence.uncertain_findings = uncertain
    evidence.needs_human_review = needs_human_review
    if needs_human_review:
        evidence.review_decision = "PENDING"
    elif evidence.review_decision == "PENDING" and not evidence.human_reviewer_id:
        evidence.review_decision = "PENDING"

    return {
        "verdict": verdict,
        "ai_source": ai_source,
        "explanation": explanation,
        "disclaimer": AI_DISCLAIMER,
        "matched": matched,
        "suspicious": suspicious,
        "uncertain": uncertain,
        "needs_human_review": needs_human_review,
    }


def _read_attachment_bytes_safe(att) -> Optional[bytes]:
    """Read sanitized preview bytes (or quarantined original only for server-side EXIF/hash verification)."""
    from app.media_service import read_private_object

    for key in (getattr(att, "preview_object_key", None), getattr(att, "object_key", None)):
        if key:
            try:
                return read_private_object(key)
            except Exception:
                continue
    return None


def _build_exif_summary_from_attachment(att, raw_bytes: Optional[bytes]) -> Dict[str, Any]:
    """Build EXIF metadata summary preferring persisted Attachment fields (extracted pre-strip)."""
    exif: Dict[str, Any] = {
        "captured_at": None,
        "timestamp_source": "missing",
        "latitude": None,
        "longitude": None,
        "gps_source": "missing",
    }
    if getattr(att, "captured_at", None) is not None:
        dt = att.captured_at
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        exif["captured_at"] = dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        exif["timestamp_source"] = "exif_stored"
    if getattr(att, "restricted_lat", None) is not None and getattr(att, "restricted_lon", None) is not None:
        exif["latitude"] = float(att.restricted_lat)
        exif["longitude"] = float(att.restricted_lon)
        exif["gps_source"] = "exif_stored"

    if raw_bytes and (exif["captured_at"] is None or exif["latitude"] is None):
        parsed = extract_exif_metadata(raw_bytes)
        if exif["captured_at"] is None and parsed.get("captured_at"):
            exif["captured_at"] = parsed["captured_at"]
            exif["timestamp_source"] = parsed.get("timestamp_source", "exif")
        if exif["latitude"] is None and parsed.get("latitude") is not None and parsed.get("longitude") is not None:
            exif["latitude"] = parsed["latitude"]
            exif["longitude"] = parsed["longitude"]
            exif["gps_source"] = parsed.get("gps_source", "exif")
    return exif


def verify_attachment_pair(
    db,
    ticket,
    baseline_att,
    after_att,
    work_note: str = "",
    landmark_confirmed: bool = False,
    enable_ai: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Unified Extension 04 verification adapter for the live Attachment + EvidenceSubmission schema.

    Reuses all deterministic anti-spoofing checks (SHA-256, pHash, dHash, 5-region crop hashes,
    cross-grievance reuse, EXIF timestamp/GPS mismatch, blur/resolution quality) and optional
    multimodal Gemini Vision comparison.

    Never auto-approves evidence and never treats missing metadata or blur as proof of fraud.
    """
    from types import SimpleNamespace
    from app.database import Attachment

    if enable_ai is None:
        enable_ai = os.getenv("EVIDENCE_ENABLE_AI", "true").strip().lower() not in ("0", "false", "no")

    base_bytes = _read_attachment_bytes_safe(baseline_att) if baseline_att else None
    after_bytes = _read_attachment_bytes_safe(after_att) if after_att else None

    # Read original (pre-strip) bytes if available so EXIF metadata can still be inspected
    from app.media_service import read_private_object
    base_orig = None
    after_orig = None
    if baseline_att and baseline_att.object_key:
        try:
            base_orig = read_private_object(baseline_att.object_key)
        except Exception:
            base_orig = base_bytes
    if after_att and after_att.object_key:
        try:
            after_orig = read_private_object(after_att.object_key)
        except Exception:
            after_orig = after_bytes

    base_hashes = compute_perceptual_hashes(base_bytes) if base_bytes else {"phash": None, "dhash": None, "mirrored_dhash": None, "rotated_dhashes": [], "crop_hashes": [], "blur_score": None, "brightness_score": None}
    after_hashes = compute_perceptual_hashes(after_bytes) if after_bytes else {"phash": None, "dhash": None, "mirrored_dhash": None, "rotated_dhashes": [], "crop_hashes": [], "blur_score": None, "brightness_score": None}

    base_exif = _build_exif_summary_from_attachment(baseline_att, base_orig) if baseline_att else {}
    after_exif = _build_exif_summary_from_attachment(after_att, after_orig) if after_att else {}

    diff_info = compute_visual_difference(base_bytes, after_bytes)
    difference_score = diff_info.get("difference_score")
    structural_corr = diff_info.get("structural_corr")
    structural_nmae = diff_info.get("structural_nmae")

    # Build temporary evidence namespace expected by run_deterministic_checks / run_gemini_vision_check
    pseudo_ev = SimpleNamespace(
        id="__current__",
        grievance_id=ticket.grievance_id,
        after_note_text=work_note or "",
        pair_structural_nmae=structural_nmae,
        pair_structural_corr=structural_corr,
        before_photo_path="present" if base_bytes else None,
        before_mime_type=getattr(baseline_att, "validated_mime", "image/jpeg") if baseline_att else None,
        before_sha256=getattr(baseline_att, "sha256", None) if baseline_att else None,
        before_phash=base_hashes["phash"],
        before_dhash=base_hashes["dhash"],
        before_mirrored_dhash=base_hashes.get("mirrored_dhash"),
        before_rotated_dhashes=base_hashes.get("rotated_dhashes", []),
        before_crop_hashes=base_hashes["crop_hashes"],
        before_width=getattr(baseline_att, "width", None) if baseline_att else None,
        before_height=getattr(baseline_att, "height", None) if baseline_att else None,
        before_blur_score=base_hashes["blur_score"],
        before_brightness_score=base_hashes.get("brightness_score"),
        before_exif_json=base_exif,
        after_photo_path="present" if after_bytes else None,
        after_mime_type=getattr(after_att, "validated_mime", "image/jpeg") if after_att else None,
        after_sha256=getattr(after_att, "sha256", None) if after_att else None,
        after_phash=after_hashes["phash"],
        after_dhash=after_hashes["dhash"],
        after_mirrored_dhash=after_hashes.get("mirrored_dhash"),
        after_rotated_dhashes=after_hashes.get("rotated_dhashes", []),
        after_crop_hashes=after_hashes["crop_hashes"],
        after_width=getattr(after_att, "width", None) if after_att else None,
        after_height=getattr(after_att, "height", None) if after_att else None,
        after_blur_score=after_hashes["blur_score"],
        after_brightness_score=after_hashes.get("brightness_score"),
        after_exif_json=after_exif,
    )

    # Cross-grievance AND prior-cycle reuse checks against prior attachments (bounded for speed)
    cur_ids = {getattr(baseline_att, "attachment_id", None), getattr(after_att, "attachment_id", None)}
    cur_cycle = int(getattr(ticket, "repair_cycle", 1) or 1)
    prior_atts = (
        db.query(Attachment)
        .filter(
            Attachment.grievance_id.isnot(None),
            ((Attachment.grievance_id != ticket.grievance_id) | (Attachment.repair_cycle < cur_cycle)),
            Attachment.attachment_id.notin_([i for i in cur_ids if i]),
            Attachment.scan_status != "REJECTED",
        )
        .order_by(Attachment.uploaded_at.desc())
        .limit(40)
        .all()
    )
    prior_pseudos = []
    for pa in prior_atts:
        p_bytes = _read_attachment_bytes_safe(pa)
        p_ph = p_dh = None
        p_crops: List[str] = []
        if p_bytes:
            try:
                ph_info = compute_perceptual_hashes(p_bytes)
                p_ph, p_dh, p_crops = ph_info["phash"], ph_info["dhash"], ph_info["crop_hashes"]
            except Exception:
                pass
        is_before = pa.purpose in ("ISSUE", "BEFORE")
        prior_pseudos.append(
            SimpleNamespace(
                id=pa.attachment_id,
                grievance_id=pa.grievance_id,
                before_sha256=pa.sha256 if is_before else None,
                before_phash=p_ph if is_before else None,
                before_dhash=p_dh if is_before else None,
                before_crop_hashes=p_crops if is_before else [],
                after_sha256=pa.sha256 if not is_before else None,
                after_phash=p_ph if not is_before else None,
                after_dhash=p_dh if not is_before else None,
                after_crop_hashes=p_crops if not is_before else [],
            )
        )

    matched, suspicious, uncertain = run_deterministic_checks(pseudo_ev, ticket, prior_pseudos)

    # Normalized resized structural / pixel difference check (catches no-change & unrelated scenes)
    if difference_score is not None and structural_corr is not None:
        existing_s_codes = {item.get("code") for item in suspicious}
        if (
            difference_score < MIN_VISUAL_CHANGE_MAE
            and structural_corr > NEAR_IDENTICAL_CORR_THRESHOLD
            and "IDENTICAL_BEFORE_AFTER" not in existing_s_codes
        ):
            suspicious.append(_make_finding(
                "NEAR_IDENTICAL_NO_CHANGE",
                f"Before and after photos show minimal visual change (difference_score={difference_score:.4f}, correlation={structural_corr:.4f}) — repair is not visible.",
                ticket.grievance_id,
            ))
        elif difference_score > UNRELATED_SCENE_MAE and structural_corr < UNRELATED_SCENE_CORR:
            suspicious.append(_make_finding(
                "UNRELATED_SCENE_MISMATCH",
                f"Before and after photos appear to show unrelated scenes (difference_score={difference_score:.4f}, correlation={structural_corr:.4f}).",
                ticket.grievance_id,
            ))
        else:
            matched.append(_make_finding(
                "VISUAL_CHANGE_PLAUSIBLE",
                f"Normalized pixel/structural comparison detected plausible change (difference_score={difference_score:.4f}).",
            ))

    if landmark_confirmed:
        matched.append(_make_finding(
            "LANDMARK_CONFIRMED_BY_OFFICER",
            "Officer attested that the same landmark is visible in both baseline and after photos.",
        ))
    else:
        uncertain.append(_make_finding(
            "LANDMARK_UNCONFIRMED",
            "Landmark continuity between baseline and after photos has not been confirmed by the officer.",
        ))

    ai_result = None
    ai_status = "NOT_RUN"
    ai_model: Optional[str] = None
    if enable_ai and (base_bytes or after_bytes):
        ai_result = run_gemini_vision_check(
            ticket=ticket,
            evidence=pseudo_ev,
            before_bytes=base_bytes,
            after_bytes=after_bytes,
            det_matched=matched,
            det_suspicious=suspicious,
            det_uncertain=uncertain,
            enable_ai=True,
        )
        if ai_result:
            ai_status = "COMPLETED"
            ai_model = str(ai_result.get("_model") or "gemini")
            explanation = mask_pii(str(ai_result.get("explanation") or "")).strip()
            for obs in ai_result.get("matched") or []:
                if str(obs).strip():
                    matched.append(_make_finding("AI_MATCHED", mask_pii(str(obs).strip())))
            for obs in ai_result.get("suspicious") or []:
                if str(obs).strip():
                    suspicious.append(_make_finding("AI_SUSPICIOUS", mask_pii(str(obs).strip())))
            for obs in ai_result.get("uncertain") or []:
                if str(obs).strip():
                    uncertain.append(_make_finding("AI_UNCERTAIN", mask_pii(str(obs).strip())))
        else:
            ai_status = "FALLBACK_DETERMINISTIC"
            explanation = (
                "Gemini Vision analysis could not run or returned invalid output; "
                "deterministic file, hash, crop, quality, timestamp, and location checks were retained for human review."
            )
    else:
        ai_status = "NOT_RUN"
        explanation = (
            "Automated visual AI comparison was not executed; deterministic integrity checks were completed. "
            "Human review is required."
        )

    if suspicious:
        verdict = "SUSPICIOUS"
    elif uncertain:
        verdict = "NEEDS_MORE_EVIDENCE"
    else:
        verdict = "PLAUSIBLE"

    uncertainty_flags: List[str] = []
    for item in suspicious + uncertain:
        code = item.get("code")
        if code and code not in uncertainty_flags:
            uncertainty_flags.append(code)
    if base_exif.get("captured_at") is None or after_exif.get("captured_at") is None:
        if "MISSING_CAPTURE_TIME" not in uncertainty_flags:
            uncertainty_flags.append("MISSING_CAPTURE_TIME")
    if base_exif.get("latitude") is None or after_exif.get("latitude") is None:
        if "MISSING_GPS_HUMAN_CHECK" not in uncertainty_flags:
            uncertainty_flags.append("MISSING_GPS_HUMAN_CHECK")

    # Flatten into structured ai_findings list compatible with JSON column
    ai_findings: List[Dict[str, Any]] = [
        {"bucket": "summary", "code": "VERDICT", "detail": verdict},
        {"bucket": "summary", "code": "AI_EXPLANATION", "detail": explanation},
        {"bucket": "disclaimer", "code": "AI_DISCLAIMER", "detail": AI_DISCLAIMER},
    ]
    if difference_score is not None:
        ai_findings.append({"bucket": "summary", "code": "DIFFERENCE_SCORE", "detail": f"{difference_score:.4f}"})
    for bucket_name, items in (("matched", matched), ("suspicious", suspicious), ("uncertain", uncertain)):
        for it in items:
            ai_findings.append({"bucket": bucket_name, **it})

    uncertainty_note = (
        f"{verdict}: {explanation} {AI_DISCLAIMER}"
    )
    return {
        "verdict": verdict,
        "difference_score": difference_score,
        "structural_corr": structural_corr,
        "ai_assessment_status": ai_status,
        "ai_model_version": ai_model,
        "ai_uncertainty": uncertainty_note,
        "ai_findings": ai_findings,
        "uncertainty_flags": uncertainty_flags,
        "matched": matched,
        "suspicious": suspicious,
        "uncertain": uncertain,
        "disclaimer": AI_DISCLAIMER,
    }
