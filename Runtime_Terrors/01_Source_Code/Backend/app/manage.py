"""
Trusted operator CLI for one-time POLICY_ADMIN bootstrap and audited recovery.

Usage (from backend/):
    python -m app.manage bootstrap-admin --email admin@example.gov.in --name "District Admin" --operator "ops-ticket-123"
    python -m app.manage recover-admin --email admin@example.gov.in --operator "ops-ticket-456"

Never exposes an HTTP bootstrap endpoint. Passwords are read securely from stdin/getpass
or HF_BOOTSTRAP_PASSWORD (never hardcoded, never logged).
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from sqlalchemy import func, text

from app.database import (
    AccountAuditEvent,
    IS_SQLITE,
    ManagerAssignment,
    SessionLocal,
    User,
    engine,
    init_db_and_load_csvs,
    utcnow,
)
from urllib.parse import quote

from app.security import (
    encrypt_mfa_secret,
    generate_salt,
    generate_totp_secret,
    hash_secret,
    verify_totp,
)

BOOTSTRAP_LOCK_ID = 784593999


def sync_hf_principal_if_present(db, user: User) -> bool:
    """Sync into `hf.principal` only when PostgreSQL `hf` schema exists.

    Unassigned legacy `OFFICER`/`DUTY_OFFICER`/`SUPERVISOR` rows lacking dept+taluka
    are intentionally NOT fabricated or synced (fails closed on `/extensions` scope check).
    """
    if IS_SQLITE:
        return False
    exists = db.execute(
        text("SELECT 1 FROM information_schema.tables WHERE table_schema='hf' AND table_name='principal'")
    ).first()
    if not exists:
        return False
    eff_role = "DUTY_OFFICER" if user.role == "OFFICER" else user.role
    dept = user.department_id
    taluka = user.taluka
    if eff_role in ("DUTY_OFFICER", "SUPERVISOR") and (not dept or not taluka):
        return False
    from app.extensions.database import metadata, sync_principal

    meta = metadata(engine)
    sync_principal(
        db,
        meta.tables["hf.principal"],
        uid=user.id,
        role=eff_role,
        department=dept if eff_role in ("DUTY_OFFICER", "SUPERVISOR") else None,
        taluka=taluka if eff_role in ("DUTY_OFFICER", "SUPERVISOR") else None,
        enabled=bool(user.is_active and user.is_verified),
    )
    return True


def bootstrap_admin(
    *,
    email: str,
    name: str,
    password: str,
    operator: str,
    district: str = "Nanded",
    mfa_secret: str | None = None,
    totp_code: str | None = None,
    db=None,
) -> dict:
    """Create the very first POLICY_ADMIN inside a locked transaction. Rejects a second run.

    Encrypts `mfa_secret` at rest (`enc:v1:...`). When `totp_code` is provided (or via
    interactive CLI), verifies the TOTP code BEFORE enabling MFA and committing.
    """
    email_norm = (email or "").strip().lower()
    if not email_norm or "@" not in email_norm:
        raise ValueError("Valid admin email is required.")
    if not (operator or "").strip():
        raise ValueError("Explicit operator identity is required.")
    if not password or len(password) < 10:
        raise ValueError("Admin password must be at least 10 characters.")

    plain_mfa = (mfa_secret or generate_totp_secret()).strip().upper()
    if totp_code is not None:
        if not verify_totp(plain_mfa, totp_code):
            raise ValueError("TOTP verification failed; refusing to enable MFA or create POLICY_ADMIN.")

    own = db is None
    session = SessionLocal() if own else db
    try:
        if not IS_SQLITE:
            session.execute(text("SELECT pg_advisory_xact_lock(:lid)"), {"lid": BOOTSTRAP_LOCK_ID})
        existing = session.query(User).filter(User.role == "POLICY_ADMIN").first()
        if existing is not None:
            raise RuntimeError("POLICY_ADMIN already exists; bootstrap is one-time only.")
        if session.query(User).filter(func.lower(User.email) == email_norm).first():
            raise RuntimeError("Email already registered; refusing to silently promote existing account.")

        salt = generate_salt()
        admin = User(
            role="POLICY_ADMIN",
            email=email_norm,
            mobile_number=None,
            name=(name or "Policy Admin").strip(),
            district=district.strip() or "Nanded",
            department_id=None,
            taluka=district.strip() or "Nanded",
            salt=salt,
            password_hash=hash_secret(password, salt),
            is_active=True,
            is_verified=True,
            mfa_enabled=True,
            mfa_secret=encrypt_mfa_secret(plain_mfa),
            session_version=1,
            invited_by_user_id=None,
        )
        session.add(admin)
        session.flush()
        session.add(
            ManagerAssignment(
                user_id=admin.id,
                manager_user_id=None,
                role="POLICY_ADMIN",
                district=admin.district,
                started_at=utcnow(),
            )
        )
        session.add(
            AccountAuditEvent(
                event_type="ADMIN_BOOTSTRAPPED",
                actor_user_id=None,
                actor_label=f"OPERATOR:{operator.strip()}",
                target_user_id=admin.id,
                detail=f"Initial POLICY_ADMIN bootstrapped for district={admin.district} (MFA verified and encrypted).",
            )
        )
        sync_hf_principal_if_present(session, admin)
        session.commit()
        return {"user_id": admin.id, "role": admin.role, "district": admin.district, "mfa_secret": plain_mfa}
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            session.close()


def recover_admin(
    *,
    email: str,
    new_password: str,
    operator: str,
    mfa_secret: str | None = None,
    totp_code: str | None = None,
    db=None,
) -> dict:
    """Audited operator recovery path when the sole POLICY_ADMIN loses access."""
    email_norm = (email or "").strip().lower()
    if not (operator or "").strip():
        raise ValueError("Explicit operator identity is required.")
    if not new_password or len(new_password) < 10:
        raise ValueError("New password must be at least 10 characters.")

    plain_mfa = (mfa_secret or generate_totp_secret()).strip().upper()
    if totp_code is not None and not verify_totp(plain_mfa, totp_code):
        raise ValueError("TOTP verification failed; refusing to rotate admin MFA.")

    own = db is None
    session = SessionLocal() if own else db
    try:
        admin = session.query(User).filter(User.role == "POLICY_ADMIN", func.lower(User.email) == email_norm).first()
        if not admin:
            raise LookupError("POLICY_ADMIN account not found.")
        salt = generate_salt()
        admin.salt = salt
        admin.password_hash = hash_secret(new_password, salt)
        admin.mfa_enabled = True
        admin.mfa_secret = encrypt_mfa_secret(plain_mfa)
        admin.is_active = True
        admin.is_verified = True
        admin.session_version = int(admin.session_version or 1) + 1
        session.add(
            AccountAuditEvent(
                event_type="ADMIN_RECOVERED",
                actor_user_id=None,
                actor_label=f"OPERATOR:{operator.strip()}",
                target_user_id=admin.id,
                detail="Operator recovery rotated password, encrypted MFA secret, and revoked prior sessions.",
            )
        )
        sync_hf_principal_if_present(session, admin)
        session.commit()
        return {"user_id": admin.id, "session_version": admin.session_version, "mfa_secret": plain_mfa}
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            session.close()


def _interactive_mfa_enroll(email: str) -> tuple[str, str]:
    """Display one-time TOTP enrollment ONLY to an interactive TTY and verify a code."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise RuntimeError(
            "Interactive TTY required for one-time MFA enrollment. "
            "Run this command directly in a local terminal."
        )
    secret = generate_totp_secret()
    issuer = "RuntimeTerrors"
    uri = f"otpauth://totp/{quote(issuer)}:{quote(email)}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"
    print("\n--- One-time MFA Enrollment (shown only in this terminal; never logged) ---")
    print(f"TOTP Setup Key: {secret}")
    print(f"otpauth URI   : {uri}")
    print("---------------------------------------------------------------------------")
    for attempt in range(3):
        code = getpass.getpass("Enter current 6-digit TOTP code to verify enrollment: ").strip()
        if verify_totp(secret, code):
            return secret, code
        print(f"Invalid code (attempt {attempt + 1}/3).")
    raise RuntimeError("MFA verification failed after 3 attempts; aborting without creating/modifying admin.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Runtime Terrors trusted operator CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_boot = sub.add_parser("bootstrap-admin", help="One-time bootstrap of initial POLICY_ADMIN")
    p_boot.add_argument("--email", required=True)
    p_boot.add_argument("--name", default="District Policy Admin")
    p_boot.add_argument("--district", default="Nanded")
    p_boot.add_argument("--operator", required=True)

    p_rec = sub.add_parser("recover-admin", help="Audited recovery for POLICY_ADMIN")
    p_rec.add_argument("--email", required=True)
    p_rec.add_argument("--operator", required=True)

    args = parser.parse_args(argv)
    init_db_and_load_csvs()
    if os.getenv("HF_BOOTSTRAP_PASSWORD"):
        raise RuntimeError("Pass the password interactively via terminal prompt (unset HF_BOOTSTRAP_PASSWORD).")
    pw = getpass.getpass("Enter secure password (min 10 chars): ")
    confirm = getpass.getpass("Confirm password: ")
    if pw != confirm:
        print("Passwords do not match.", file=sys.stderr)
        return 1
    mfa_secret, totp_code = _interactive_mfa_enroll(args.email.strip().lower())
    if args.cmd == "bootstrap-admin":
        res = bootstrap_admin(
            email=args.email,
            name=args.name,
            password=pw,
            operator=args.operator,
            district=args.district,
            mfa_secret=mfa_secret,
            totp_code=totp_code,
        )
        print(f"Bootstrapped POLICY_ADMIN user_id={res['user_id']} district={res['district']} (MFA verified & encrypted at rest).")
        return 0
    res = recover_admin(
        email=args.email,
        new_password=pw,
        operator=args.operator,
        mfa_secret=mfa_secret,
        totp_code=totp_code,
    )
    print(f"Recovered POLICY_ADMIN user_id={res['user_id']} session_version={res['session_version']} (MFA verified & rotated).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
