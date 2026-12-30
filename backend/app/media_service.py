"""
Private image validation, metadata stripping, quarantine storage, and scanning service.

STRICTLY NO AI / NO GEMINI / NO PIXEL INFERENCE / NO LOCATION CLAIMS.
Supports JPEG, PNG, and static WebP only:
- Max size: 5 MiB (5,242,880 bytes)
- Max pixels: 16 MP (16,000,000 px)
- Max ISSUE photos per case: 5
- Rejects SVG, executables, archives, PDFs, animated WebP/APNG/GIF, and malformed files.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import struct
from pathlib import Path
from typing import Optional, Tuple

MAX_IMAGE_BYTES = 5 * 1024 * 1024          # 5 MiB
MAX_IMAGE_PIXELS = 16_000_000              # 16 MP
MAX_ISSUE_IMAGES_PER_CASE = 5
MAX_MULTIPART_IMAGE_BYTES = 5_767_168      # 5.5 MiB (image + bounded multipart overhead)

ALLOWED_MIME_BY_FORMAT = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}

ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def validate_upload_extension(filename: Optional[str]) -> None:
    """Reject clearly disallowed file extensions before reading/uploading bytes."""
    if not filename:
        return
    ext = os.path.splitext(filename.strip().lower())[1]
    if ext and ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise MediaValidationError(
            f"Unsupported file extension '{ext}'. Allowed: .jpg, .jpeg, .png, .webp.",
            415,
        )

_STORAGE_ROOT = Path(
    os.getenv(
        "PRIVATE_MEDIA_DIR",
        str(Path(__file__).resolve().parents[1] / "private_media"),
    )
)


class MediaValidationError(ValueError):
    def __init__(self, message: str, status_code: int = 415):
        super().__init__(message)
        self.status_code = status_code


def _detect_dangerous_payload(data: bytes) -> Optional[str]:
    head = data[:512].lstrip()
    low = head.lower()
    if low.startswith(b"<?xml") or b"<svg" in low:
        return "SVG/XML content is not permitted."
    if data[:2] == b"MZ" or data[:4] == b"\x7fELF":
        return "Executable content is not permitted."
    if data[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08") or data[:6] == b"7z\xbc\xaf\x27\x1c" or data[:4] == b"Rar!":
        return "Archive files are not permitted."
    if data[:5] == b"%PDF-":
        return "PDF documents are not permitted on image endpoints."
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "GIF images are not permitted. Use JPEG, PNG, or static WebP."
    return None


def _parse_jpeg(data: bytes) -> Tuple[int, int, int]:
    """Validate JPEG structure, count frames (reject multi-frame), return (w, h, frames)."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise MediaValidationError("Invalid JPEG signature.", 415)
    pos = 2
    width = height = 0
    sof_count = 0
    saw_eoi = False
    n = len(data)
    while pos < n:
        if data[pos] != 0xFF:
            raise MediaValidationError("Malformed JPEG stream.", 415)
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker == 0xD9:  # EOI
            saw_eoi = True
            break
        if marker == 0x00 or marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        if pos + 2 > n:
            raise MediaValidationError("Truncated JPEG segment.", 415)
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            raise MediaValidationError("Corrupted JPEG segment length.", 415)
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if seg_len < 8:
                raise MediaValidationError("Truncated JPEG SOF header.", 415)
            height, width = struct.unpack(">HH", data[pos + 3 : pos + 7])
            sof_count += 1
        if marker == 0xDA:  # Start of Scan; rest is entropy-coded data until EOI
            if data.rstrip()[-2:] == b"\xff\xd9":
                saw_eoi = True
            break
        pos += seg_len
    if not width or not height or sof_count == 0 or not saw_eoi:
        raise MediaValidationError("Malformed or incomplete JPEG image.", 415)
    if sof_count > 1:
        raise MediaValidationError("Multi-frame JPEG images are not permitted.", 415)
    return width, height, 1


def _strip_jpeg_metadata(data: bytes) -> bytes:
    """Remove APP1..APP15 (EXIF/XMP/IPTC) and COM metadata segments from JPEG."""
    out = bytearray(b"\xff\xd8")
    pos = 2
    n = len(data)
    while pos < n:
        if data[pos] != 0xFF:
            out.extend(data[pos:])
            break
        marker_start = pos
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            out.extend(b"\xff\xd9")
            break
        if marker == 0xDA:
            out.extend(data[marker_start:])
            break
        if pos + 2 > n:
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        seg_end = pos + seg_len
        # Strip APP1-APP15 (0xE1..0xEF) and COM (0xFE); keep APP0 (JFIF) and DQT/DHT/SOF.
        if (0xE1 <= marker <= 0xEF) or marker == 0xFE:
            pos = seg_end
            continue
        out.extend(data[marker_start:seg_end])
        pos = seg_end
    return bytes(out)


def _parse_png(data: bytes) -> Tuple[int, int, int]:
    """Validate PNG signature, IHDR dimensions, reject APNG (`acTL`)."""
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise MediaValidationError("Invalid PNG signature.", 415)
    pos = 8
    width = height = 0
    saw_ihdr = False
    saw_iend = False
    n = len(data)
    while pos + 8 <= n:
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_data_start = pos + 8
        chunk_end = chunk_data_start + length + 4  # include CRC
        if chunk_end > n:
            raise MediaValidationError("Truncated PNG chunk.", 415)
        if ctype == b"IHDR":
            if length != 13 or saw_ihdr:
                raise MediaValidationError("Malformed PNG IHDR chunk.", 415)
            width, height = struct.unpack(">II", data[chunk_data_start : chunk_data_start + 8])
            saw_ihdr = True
        elif ctype == b"acTL":
            raise MediaValidationError("Animated PNG (APNG) is not permitted.", 415)
        elif ctype == b"IEND":
            saw_iend = True
            break
        pos = chunk_end
    if not saw_ihdr or not saw_iend or width <= 0 or height <= 0:
        raise MediaValidationError("Malformed or incomplete PNG image.", 415)
    return width, height, 1


def _strip_png_metadata(data: bytes) -> bytes:
    """Keep critical chunks (`IHDR`, `PLTE`, `IDAT`, `IEND`) and `tRNS`; drop EXIF/text/time."""
    keep = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS"}
    out = bytearray(data[:8])
    pos = 8
    n = len(data)
    while pos + 8 <= n:
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_end = pos + 8 + length + 4
        if chunk_end > n:
            break
        if ctype in keep:
            out.extend(data[pos:chunk_end])
        if ctype == b"IEND":
            break
        pos = chunk_end
    return bytes(out)


def _parse_webp(data: bytes) -> Tuple[int, int, int]:
    """Validate static WebP container, reject animated (`ANIM`/`ANMF`), return (w, h, 1)."""
    if len(data) < 21 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise MediaValidationError("Invalid WebP signature.", 415)
    riff_size = struct.unpack("<I", data[4:8])[0]
    if riff_size + 8 > len(data) + 1:
        raise MediaValidationError("Truncated WebP file.", 415)
    pos = 12
    n = len(data)
    width = height = 0
    while pos + 8 <= n:
        chunk_id = data[pos : pos + 4]
        chunk_len = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        cstart = pos + 8
        cend = cstart + chunk_len
        if cend > n:
            raise MediaValidationError("Truncated WebP chunk.", 415)
        if chunk_id in (b"ANIM", b"ANMF"):
            raise MediaValidationError("Animated WebP is not permitted.", 415)
        if chunk_id == b"VP8X" and chunk_len >= 10:
            flags = data[cstart]
            if flags & 0x02:  # animation bit
                raise MediaValidationError("Animated WebP is not permitted.", 415)
            width = 1 + int.from_bytes(data[cstart + 4 : cstart + 7], "little")
            height = 1 + int.from_bytes(data[cstart + 7 : cstart + 10], "little")
        elif chunk_id == b"VP8 " and chunk_len >= 10 and not width:
            if data[cstart + 3 : cstart + 6] == b"\x9d\x01\x2a":
                w_raw, h_raw = struct.unpack("<HH", data[cstart + 6 : cstart + 10])
                width, height = w_raw & 0x3FFF, h_raw & 0x3FFF
        elif chunk_id == b"VP8L" and chunk_len >= 5 and not width:
            if data[cstart] == 0x2F:
                bits = struct.unpack("<I", data[cstart + 1 : cstart + 5])[0]
                width = 1 + (bits & 0x3FFF)
                height = 1 + ((bits >> 14) & 0x3FFF)
        pos = cend + (chunk_len & 1)
    if width <= 0 or height <= 0:
        raise MediaValidationError("Malformed WebP image dimensions.", 415)
    return width, height, 1


def _strip_webp_metadata(data: bytes) -> bytes:
    """Drop EXIF and XMP metadata chunks from static WebP and rebuild RIFF length."""
    chunks = bytearray()
    pos = 12
    n = len(data)
    while pos + 8 <= n:
        chunk_id = data[pos : pos + 4]
        chunk_len = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        cend = pos + 8 + chunk_len
        pad = chunk_len & 1
        if cend > n:
            break
        if chunk_id in (b"EXIF", b"XMP "):
            pos = cend + pad
            continue
        chunks.extend(data[pos : min(n, cend + pad)])
        pos = cend + pad
    total = 4 + len(chunks)
    return b"RIFF" + struct.pack("<I", total) + b"WEBP" + bytes(chunks)


def validate_and_inspect_image(data: bytes) -> dict:
    """Validate signature, size, frame count, and dimensions. Never calls AI."""
    if not data:
        raise MediaValidationError("Uploaded image is empty.", 400)
    if len(data) > MAX_IMAGE_BYTES:
        raise MediaValidationError("Image exceeds 5 MiB limit.", 413)

    # Check real raster magic bytes FIRST so legitimate PNG/JPEG/WebP photos carrying
    # XMP/XML metadata chunks (e.g. from Windows, macOS, phones, Canva) are not
    # falsely rejected as SVG/XML. Structural parsers still validate every chunk.
    if data[:2] == b"\xff\xd8":
        fmt = "jpeg"
        w, h, frames = _parse_jpeg(data)
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        fmt = "png"
        w, h, frames = _parse_png(data)
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        fmt = "webp"
        w, h, frames = _parse_webp(data)
    else:
        danger = _detect_dangerous_payload(data)
        if danger:
            raise MediaValidationError(danger, 415)
        raise MediaValidationError("Unsupported image format. Allowed: JPEG, PNG, static WebP.", 415)

    if frames != 1:
        raise MediaValidationError("Only single-frame static images are allowed.", 415)
    if w <= 0 or h <= 0 or (w * h) > MAX_IMAGE_PIXELS:
        raise MediaValidationError("Image dimensions exceed 16 megapixels limit.", 415)

    return {
        "format": fmt,
        "mime_type": ALLOWED_MIME_BY_FORMAT[fmt],
        "width": w,
        "height": h,
        "byte_size": len(data),
        "frame_count": frames,
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def strip_image_metadata(data: bytes, fmt: str) -> bytes:
    """Return a metadata-stripped sanitized preview byte payload."""
    if fmt == "jpeg":
        return _strip_jpeg_metadata(data)
    if fmt == "png":
        return _strip_png_metadata(data)
    if fmt == "webp":
        return _strip_webp_metadata(data)
    raise MediaValidationError("Unsupported format for sanitization.", 415)


def _ensure_storage_dir(subdir: str) -> Path:
    d = _STORAGE_ROOT / subdir
    d.mkdir(parents=True, exist_ok=True)
    return d


def store_private_object(
    data: bytes,
    ext: str,
    subdir: str = "quarantine",
    content_type: Optional[str] = None,
) -> str:
    """Store bytes privately under an opaque generated object key via S3-compatible storage (or local fallback)."""
    from app.storage import generate_object_key, put_object

    safe_ext = ext.lstrip(".").lower()
    if safe_ext not in ALLOWED_MIME_BY_FORMAT:
        safe_ext = "bin"
    object_key = generate_object_key(safe_ext, subdir=subdir)
    mime = content_type or ALLOWED_MIME_BY_FORMAT.get(safe_ext, "application/octet-stream")
    return put_object(data, object_key, content_type=mime)


def read_private_object(object_key: str) -> bytes:
    """Read a private object from S3-compatible storage (or local fallback)."""
    from app.storage import get_object_bytes

    return get_object_bytes(object_key)


def delete_private_object(object_key: Optional[str]) -> None:
    """Best-effort delete of a private object from S3-compatible storage (or local fallback)."""
    from app.storage import delete_object

    delete_object(object_key)


def scan_and_sanitize_attachment(db, attachment_id: str) -> Optional[dict]:
    """Isolated scanner worker step: validate quarantined bytes, strip metadata, publish sanitized preview.

    Separates scanner authority from human accounts. Zero AI/vision calls.
    """
    from app.database import Attachment

    att = db.query(Attachment).filter(Attachment.attachment_id == attachment_id).first()
    if not att:
        return None
    if att.scan_status == "CLEAN":
        return {"attachment_id": att.attachment_id, "scan_status": "CLEAN"}
    try:
        raw = read_private_object(att.object_key)
        meta = validate_and_inspect_image(raw)

        # Extract available EXIF timestamp/GPS BEFORE stripping metadata from the preview copy.
        # Note: EXIF metadata is stored as an unverified client/camera hint — never proof of location/time.
        exif_note = "no_exif"
        try:
            from datetime import datetime, timezone
            from app.evidence_verifier import extract_exif_metadata

            exif = extract_exif_metadata(raw)
            notes = []
            if exif.get("captured_at") and att.captured_at is None:
                s = str(exif["captured_at"]).replace("Z", "+00:00")
                dt = datetime.fromisoformat(s)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                att.captured_at = dt.astimezone(timezone.utc)
                notes.append("exif_time")
            elif att.captured_at is None:
                notes.append("missing_time")

            if (
                exif.get("latitude") is not None
                and exif.get("longitude") is not None
                and att.restricted_lat is None
            ):
                att.restricted_lat = float(exif["latitude"])
                att.restricted_lon = float(exif["longitude"])
                notes.append("exif_gps")
            elif att.restricted_lat is None:
                notes.append("missing_gps")

            exif_note = ",".join(notes) if notes else "exif_checked"
        except Exception:
            exif_note = "exif_unreadable"

        clean_bytes = strip_image_metadata(raw, meta["format"])
        preview_key = store_private_object(
            clean_bytes,
            meta["format"],
            subdir="previews",
            content_type=meta["mime_type"],
        )
        att.preview_object_key = preview_key
        att.scan_status = "CLEAN"
        att.scan_reason = f"Validated signature/dimensions/single-frame; preview metadata stripped; {exif_note} (unverified hint, no visual AI)."
        db.commit()
        return {"attachment_id": att.attachment_id, "scan_status": "CLEAN", "preview_key": preview_key, "metadata_status": exif_note}
    except Exception as exc:
        att.scan_status = "REJECTED"
        att.scan_reason = str(exc)[:255]
        db.commit()
        return {"attachment_id": att.attachment_id, "scan_status": "REJECTED", "reason": att.scan_reason}
