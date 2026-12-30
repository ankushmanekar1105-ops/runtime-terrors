"""
Persistent S3-compatible object storage helper (Neon Object Storage / R2 / AWS S3).

Uses `boto3` with SigV4 + path-style addressing whenever all 5 env vars are set:
- AWS_ENDPOINT_URL_S3
- AWS_ACCESS_KEY_ID
- AWS_SECRET_ACCESS_KEY
- AWS_REGION
- STORAGE_BUCKET

Falls back cleanly to local `./storage_uploads/` ONLY when S3 env vars are unset,
logging a clear startup warning so ephemeral cloud hosts (e.g. Render) notice immediately.
"""
from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_LEGACY_PRIVATE_MEDIA_DIR = _BACKEND_DIR / "private_media"

_cached_client_key: Optional[tuple[str, str, str, str, str]] = None
_cached_client = None
_fallback_warned = False


class StorageError(RuntimeError):
    """Raised when the underlying object storage backend fails to read or write."""


def get_s3_config() -> Optional[dict[str, str]]:
    """Return S3 config dict if ALL required env vars are present and non-empty."""
    endpoint = os.getenv("AWS_ENDPOINT_URL_S3", "").strip()
    access_key = os.getenv("AWS_ACCESS_KEY_ID", "").strip()
    secret_key = os.getenv("AWS_SECRET_ACCESS_KEY", "").strip()
    region = os.getenv("AWS_REGION", "").strip()
    bucket = os.getenv("STORAGE_BUCKET", "").strip()
    if endpoint and access_key and secret_key and region and bucket:
        return {
            "endpoint_url": endpoint,
            "aws_access_key_id": access_key,
            "aws_secret_access_key": secret_key,
            "region_name": region,
            "bucket": bucket,
        }
    return None


def is_s3_enabled() -> bool:
    return get_s3_config() is not None


def get_local_storage_dir() -> Path:
    raw = os.getenv("LOCAL_STORAGE_DIR") or os.getenv("PRIVATE_MEDIA_DIR") or ""
    if raw.strip():
        return Path(raw.strip())
    return _BACKEND_DIR / "storage_uploads"


def missing_s3_env_vars() -> list[str]:
    """Return names of required S3 env vars that are missing or blank (never values)."""
    required = (
        "AWS_ENDPOINT_URL_S3",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_REGION",
        "STORAGE_BUCKET",
    )
    return [name for name in required if not os.getenv(name, "").strip()]


def log_storage_backend_status() -> str:
    """Log active storage backend once at startup and return its mode ('s3' or 'local')."""
    global _fallback_warned
    cfg = get_s3_config()
    if cfg is not None:
        logger.info(
            "Object storage active: S3-compatible bucket=%s region=%s endpoint=%s (path-style SigV4)",
            cfg["bucket"],
            cfg["region_name"],
            cfg["endpoint_url"],
        )
        return "s3"
    local_dir = get_local_storage_dir()
    if not _fallback_warned:
        missing = missing_s3_env_vars()
        logger.warning(
            "S3 env vars not fully configured — missing/empty: %s. Falling back to local ephemeral "
            "storage at %s — files WILL be lost on container restart/redeploy.",
            ", ".join(missing),
            local_dir,
        )
        _fallback_warned = True
    return "local"


def _get_s3_client(cfg: dict[str, str]):
    global _cached_client_key, _cached_client
    key = (
        cfg["endpoint_url"],
        cfg["aws_access_key_id"],
        cfg["aws_secret_access_key"],
        cfg["region_name"],
        cfg["bucket"],
    )
    if _cached_client is not None and _cached_client_key == key:
        return _cached_client
    try:
        import boto3
        from botocore.config import Config
    except Exception as exc:
        raise StorageError(f"boto3 is required for S3-compatible storage: {type(exc).__name__}") from exc

    _cached_client = boto3.client(
        "s3",
        endpoint_url=cfg["endpoint_url"],
        aws_access_key_id=cfg["aws_access_key_id"],
        aws_secret_access_key=cfg["aws_secret_access_key"],
        region_name=cfg["region_name"],
        config=Config(s3={"addressing_style": "path"}, signature_version="s3v4"),
    )
    _cached_client_key = key
    return _cached_client


def reset_s3_client_cache() -> None:
    """Clear cached boto3 client (useful in tests when swapping env vars)."""
    global _cached_client_key, _cached_client
    _cached_client_key = None
    _cached_client = None


def generate_object_key(ext: str, subdir: str = "quarantine") -> str:
    safe_sub = (subdir or "quarantine").strip().strip("/").replace("\\", "/")
    safe_ext = (ext or "bin").lstrip(".").lower()
    if not safe_ext.isalnum():
        safe_ext = "bin"
    return f"{safe_sub}/{secrets.token_hex(16)}.{safe_ext}"


def _safe_local_path(base: Path, object_key: str) -> Path:
    root = base.resolve()
    target = (root / object_key).resolve()
    if not str(target).startswith(str(root) + os.sep) and target != root:
        raise FileNotFoundError("Invalid object key.")
    return target


def put_object(
    data: bytes,
    object_key: str,
    content_type: str = "application/octet-stream",
) -> str:
    """Write bytes to persistent S3-compatible storage (or local fallback)."""
    cfg = get_s3_config()
    if cfg is not None:
        try:
            client = _get_s3_client(cfg)
            client.put_object(
                Bucket=cfg["bucket"],
                Key=object_key,
                Body=data,
                ContentType=content_type or "application/octet-stream",
            )
            return object_key
        except StorageError:
            raise
        except Exception as exc:
            logger.error("S3 put_object failed for key=%s: %s", object_key, type(exc).__name__)
            raise StorageError(f"Object storage upload failed: {type(exc).__name__}") from exc

    try:
        local_dir = get_local_storage_dir()
        target = _safe_local_path(local_dir, object_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return object_key
    except Exception as exc:
        logger.error("Local storage write failed for key=%s: %s", object_key, type(exc).__name__)
        raise StorageError(f"Local storage upload failed: {type(exc).__name__}") from exc


def get_object_bytes(object_key: str) -> bytes:
    """Read bytes from S3-compatible storage (or local fallback)."""
    cfg = get_s3_config()
    if cfg is not None:
        try:
            from botocore.exceptions import ClientError
        except ImportError:
            ClientError = ()  # type: ignore[misc,assignment]
        try:
            client = _get_s3_client(cfg)
            resp = client.get_object(Bucket=cfg["bucket"], Key=object_key)
            return resp["Body"].read()
        except ClientError as exc:  # type: ignore[misc]
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("NoSuchKey", "404", "NotFound"):
                raise FileNotFoundError(f"Object not found: {object_key}") from exc
            logger.error("S3 get_object failed for key=%s: %s", object_key, code or type(exc).__name__)
            raise StorageError(f"Object storage read failed: {code or type(exc).__name__}") from exc
        except FileNotFoundError:
            raise
        except StorageError:
            raise
        except Exception as exc:
            logger.error("S3 get_object error for key=%s: %s", object_key, type(exc).__name__)
            raise StorageError(f"Object storage read failed: {type(exc).__name__}") from exc

    target = _safe_local_path(get_local_storage_dir(), object_key)
    if target.exists():
        return target.read_bytes()
    # Read-only compatibility fallback for pre-migration local dev files in ./private_media
    if _LEGACY_PRIVATE_MEDIA_DIR.exists():
        legacy = _safe_local_path(_LEGACY_PRIVATE_MEDIA_DIR, object_key)
        if legacy.exists():
            return legacy.read_bytes()
    raise FileNotFoundError(f"Object not found: {object_key}")


def presign_get_url(object_key: str, expires_in: int = 300) -> Optional[str]:
    """Return a short-lived presigned GET URL when S3 is enabled, else None."""
    cfg = get_s3_config()
    if cfg is None:
        return None
    ttl = max(30, min(3600, int(expires_in or 300)))
    try:
        client = _get_s3_client(cfg)
        return client.generate_presigned_url(
            ClientMethod="get_object",
            Params={"Bucket": cfg["bucket"], "Key": object_key},
            ExpiresIn=ttl,
        )
    except Exception as exc:
        logger.error("S3 presign_get_url failed for key=%s: %s", object_key, type(exc).__name__)
        raise StorageError(f"Failed to generate presigned URL: {type(exc).__name__}") from exc


def delete_object(object_key: Optional[str]) -> None:
    """Best-effort cleanup delete (never raises)."""
    if not object_key:
        return
    cfg = get_s3_config()
    if cfg is not None:
        try:
            client = _get_s3_client(cfg)
            client.delete_object(Bucket=cfg["bucket"], Key=object_key)
        except Exception as exc:
            logger.warning("S3 delete_object failed for key=%s: %s", object_key, type(exc).__name__)
        return

    try:
        target = _safe_local_path(get_local_storage_dir(), object_key)
        if target.exists():
            target.unlink()
    except OSError:
        pass
