from fastapi import FastAPI, Depends, HTTPException
from .database import HostPool
from .main import app as child, subject


def install(
    host: FastAPI,
    *,
    engine,
    current_user,
    user_id,
    sensitive_override,
    legacy_evidence=None,
    local_advisor=None,
):
    """Install once per process before any catch-all frontend route."""
    if hasattr(child.state, "pool") or any(
        getattr(r, "path", None) == "/extensions" for r in host.routes
    ):
        raise RuntimeError("Extensions already configured or prefix occupied")

    def verified(user=Depends(current_user)):
        uid = user_id(user) if user is not None else None
        if uid is None or not str(uid).strip():
            raise HTTPException(401, "authentication required")
        return str(uid)

    if not callable(sensitive_override):
        raise TypeError("Bind trusted V1 C030 rule")
    child.state.sensitive_override = sensitive_override
    child.state.pool = HostPool(engine)
    child.state.legacy_evidence = legacy_evidence
    child.state.local_advisor = local_advisor
    child.dependency_overrides[subject] = verified
    host.mount("/extensions", child, name="runtime_extensions")
    return child
