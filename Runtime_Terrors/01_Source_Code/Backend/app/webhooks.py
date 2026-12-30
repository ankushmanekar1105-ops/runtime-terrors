"""
Outbound HMAC-SHA256 signed webhook dispatcher with audit persistence.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger(__name__)


def _get_webhook_secret() -> str:
    return os.getenv("WEBHOOK_SECRET", "dev-webhook-secret")


def _get_timeout() -> float:
    try:
        return max(1.0, float(os.getenv("WEBHOOK_TIMEOUT_SECONDS", "5.0")))
    except ValueError:
        return 5.0


def sign_payload(payload_bytes: bytes, secret: str | None = None) -> str:
    """Return `sha256=<hex_hmac>` signature for the raw JSON bytes."""
    key = (secret if secret is not None else _get_webhook_secret()).encode("utf-8")
    digest = hmac.new(key, payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(payload_bytes: bytes, signature: str, secret: str | None = None) -> bool:
    """Constant-time verification of `X-Webhook-Signature`."""
    expected = sign_payload(payload_bytes, secret=secret)
    return hmac.compare_digest(expected, (signature or "").strip())


def dispatch_webhook(
    grievance_id: str,
    event_type: str,
    target_url: str,
    payload: Dict[str, Any],
    channel: str = "WEBHOOK",
    db=None,
    send_http: bool = True,
):
    """Send a signed outbound HTTP POST (or simulate) and persist a WebhookLog row."""
    from app.database import SessionLocal, WebhookLog

    body_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str).encode("utf-8")
    signature = sign_payload(body_bytes)
    headers = {
        "Content-Type": "application/json",
        "X-Webhook-Event": event_type,
        "X-Grievance-Id": grievance_id,
        "X-Webhook-Signature": signature,
    }

    status_code = 0
    delivery_status = "SIMULATED"
    response_body = ""
    attempt_count = 1

    if send_http and target_url and target_url.startswith(("http://", "https://")):
        try:
            with httpx.Client(timeout=_get_timeout()) as client:
                resp = client.post(target_url, content=body_bytes, headers=headers)
            status_code = resp.status_code
            response_body = (resp.text or "")[:1000]
            delivery_status = "SUCCESS" if 200 <= status_code < 300 else "FAILED"
        except Exception as exc:
            delivery_status = "FAILED"
            response_body = f"{type(exc).__name__}: {exc}"[:1000]
            logger.warning(
                "Webhook delivery failed for %s (%s) -> %s: %s",
                grievance_id, event_type, target_url, type(exc).__name__,
            )
    else:
        status_code = 200
        delivery_status = "SIMULATED"
        response_body = f"Simulated {channel} notification dispatched."

    own_session = db is None
    session = SessionLocal() if own_session else db
    try:
        log = WebhookLog(
            grievance_id=grievance_id,
            event_type=event_type,
            target_url=target_url or f"simulated://{channel.lower()}",
            channel=channel,
            payload=payload,
            status_code=status_code,
            delivery_status=delivery_status,
            response_body=response_body,
            attempt_count=attempt_count,
            signature=signature,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
        session.add(log)
        session.commit()
        session.refresh(log)
        return log
    finally:
        if own_session:
            session.close()
