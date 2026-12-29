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

import hashlib
import hmac
import logging
import os
import secrets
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
) -> str:
    """Encode signed JWT with sub, role, identifier, name, taluka, iat, exp, jti."""
    now = datetime.now(timezone.utc)
    ttl = expires_minutes if expires_minutes is not None else _get_jwt_expire_minutes()
    payload: Dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "identifier": identifier,
        "name": name,
        "taluka": taluka,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl)).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, _get_jwt_secret(), algorithm=_get_jwt_algorithm())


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
