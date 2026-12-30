"""
Security & Authentication layer for Runtime Terrors (HackFusion 4.0).

Password / PIN Hashing:
- Per-user 128-bit random hex salt (`secrets.token_hex(16)`) stored in `users.salt`.
- HMAC-SHA256 pre-hash with optional server-side `AUTH_PEPPER` (64-byte ASCII hex digest,
  avoiding bcrypt's 72-byte input limit).
- Adaptive bcrypt (`rounds=BCRYPT_ROUNDS`, default 12).
- Constant-time verification via `bcrypt.checkpw`.

Stateless JWT:
- PyJWT (`HS256` default via `JWT_ALGORITHM`).
- Claims: `sub`, `role`, `identifier`, `name`, `taluka`, `iat`, `exp`, `jti`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import struct
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

import bcrypt
import jwt

logger = logging.getLogger(__name__)

_ephemeral_jwt_secret = secrets.token_urlsafe(48)


def _get_jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET_KEY", "").strip()
    if not secret:
        logger.warning("JWT_SECRET_KEY not set; using ephemeral in-memory secret.")
        return _ephemeral_jwt_secret
    return secret


def _get_jwt_algorithm() -> str:
    return os.getenv("JWT_ALGORITHM", "HS256").strip() or "HS256"


def _get_jwt_expire_minutes() -> int:
    try:
        return max(1, int(os.getenv("JWT_EXPIRE_MINUTES", "1440")))
    except ValueError:
        return 1440


def _get_auth_pepper() -> str:
    return os.getenv("AUTH_PEPPER", "")


def _get_bcrypt_rounds() -> int:
    try:
        return min(15, max(4, int(os.getenv("BCRYPT_ROUNDS", "12"))))
    except ValueError:
        return 12


def generate_salt() -> str:
    """Return secrets.token_hex(16) (32 hex chars = 128 bits)."""
    return secrets.token_hex(16)


def _prehash(plain_secret: str, salt: str) -> bytes:
    key = f"{_get_auth_pepper()}:{salt}".encode("utf-8")
    msg = (plain_secret or "").encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest().encode("ascii")


def hash_secret(plain_secret: str, salt: str) -> str:
    """HMAC-SHA256(key=f'{AUTH_PEPPER}:{salt}', msg=plain_secret) -> bcrypt.hashpw(..., rounds)."""
    digest = _prehash(plain_secret, salt)
    hashed = bcrypt.hashpw(digest, bcrypt.gensalt(rounds=_get_bcrypt_rounds()))
    return hashed.decode("utf-8")


def verify_secret(plain_secret: str, salt: str, stored_hash: str) -> bool:
    """Recompute salted HMAC-SHA256 prehash and verify with bcrypt.checkpw."""
    if not salt or not stored_hash:
        return False
    try:
        digest = _prehash(plain_secret, salt)
        return bcrypt.checkpw(digest, stored_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(
    user_id: int,
    role: str,
    identifier: str,
    name: str,
    taluka: str,
    expires_minutes: int | None = None,
    session_version: int = 1,
    district: str = "Nanded",
    department_id: str | None = None,
) -> str:
    """Encode signed JWT with sub, role, identifier, name, taluka, district, department_id, sv, iat, exp, jti."""
    now = datetime.now(timezone.utc)
    ttl = expires_minutes if expires_minutes is not None else _get_jwt_expire_minutes()
    payload: Dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "identifier": identifier,
        "name": name,
        "taluka": taluka,
        "district": district,
        "department_id": department_id,
        "sv": int(session_version),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl)).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, _get_jwt_secret(), algorithm=_get_jwt_algorithm())


def generate_opaque_token() -> tuple[str, str]:
    """Return (raw_token, sha256_hex_digest). Store only digest; deliver raw token via private mock inbox."""
    raw = secrets.token_urlsafe(32)
    return raw, digest_token(raw)


def digest_token(raw_token: str) -> str:
    return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()


def generate_totp_secret() -> str:
    """Generate a base32-encoded 160-bit RFC 6238 TOTP secret (stdlib only)."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def compute_totp(secret_b32: str, for_time: int | None = None, period: int = 30, digits: int = 6) -> str:
    """Compute RFC 6238 TOTP code using HMAC-SHA1."""
    padded = secret_b32.strip().upper().replace(" ", "")
    padded += "=" * ((8 - len(padded) % 8) % 8)
    key = base64.b32decode(padded, casefold=True)
    counter = int((for_time if for_time is not None else time.time()) // period)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def _mfa_fernet():
    """Derive a deterministic Fernet key from MFA_ENCRYPTION_KEY or AUTH_PEPPER+JWT_SECRET_KEY."""
    from cryptography.fernet import Fernet

    raw_key = os.getenv("MFA_ENCRYPTION_KEY", "").strip()
    if raw_key:
        material = raw_key.encode("utf-8")
    else:
        secret = f"{_get_auth_pepper()}:{_get_jwt_secret()}:mfa-v1".encode("utf-8")
        material = secret
    derived = base64.urlsafe_b64encode(hashlib.sha256(material).digest())
    return Fernet(derived)


def encrypt_mfa_secret(plain_b32: str) -> str:
    """Encrypt a TOTP base32 secret at rest with Fernet (`enc:v1:...`)."""
    cleaned = (plain_b32 or "").strip().upper().replace(" ", "")
    if not cleaned:
        raise ValueError("MFA secret cannot be empty.")
    if cleaned.startswith("ENC:V1:"):
        return plain_b32
    token = _mfa_fernet().encrypt(cleaned.encode("utf-8")).decode("ascii")
    return f"enc:v1:{token}"


def decrypt_mfa_secret(stored_value: str) -> str:
    """Decrypt an `enc:v1:...` stored TOTP secret (supports legacy plaintext during migration)."""
    val = (stored_value or "").strip()
    if not val:
        return ""
    if val.startswith("enc:v1:"):
        try:
            return _mfa_fernet().decrypt(val[7:].encode("ascii")).decode("utf-8")
        except Exception:
            return ""
    return val


def verify_totp(secret_b32: str, code: str, window: int = 1, period: int = 30) -> bool:
    """Constant-time RFC 6238 TOTP check allowing +/- `window` time steps."""
    plain = decrypt_mfa_secret(secret_b32)
    if not plain or not code or not code.strip().isdigit() or len(code.strip()) != 6:
        return False
    now = int(time.time())
    candidate = code.strip()
    for step in range(-window, window + 1):
        expected = compute_totp(plain, for_time=now + step * period, period=period)
        if hmac.compare_digest(expected, candidate):
            return True
    return False


def decode_access_token(token: str) -> Dict[str, Any]:
    """Decode & validate signature + required claims (sub, role, identifier, exp); raise ValueError on failure."""
    if not token:
        raise ValueError("Missing authentication token.")
    try:
        claims = jwt.decode(
            token,
            _get_jwt_secret(),
            algorithms=[_get_jwt_algorithm()],
            options={"require": ["sub", "role", "identifier", "exp"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ValueError("Authentication token has expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise ValueError("Invalid authentication token.") from exc

    if not claims.get("sub") or not claims.get("role") or not claims.get("identifier"):
        raise ValueError("Token is missing required identity claims.")
    return claims
