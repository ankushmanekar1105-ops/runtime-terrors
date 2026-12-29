"""Read-only adapter mapping host SQLAlchemy ORM rows into `extensions.v1` inputs.

Does NOT modify any tables or execute imports on import/startup.
Call `build_v1_import_payload(db)` explicitly during a controlled write pause.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import List, Tuple

from sqlalchemy.orm import Session

from app.database import CategoryMaster, DepartmentDirectory, GrievanceTicket
from app.extensions import v1


def _aware_utc(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def build_v1_import_payload(
    db: Session,
) -> Tuple[List[v1.Department], List[v1.Category], List[v1.OpenCase]]:
    """Normalize existing host rows into validated `extensions.v1` records."""
    dept_rows = db.query(DepartmentDirectory).order_by(DepartmentDirectory.department_id.asc()).all()
    departments: List[v1.Department] = []
    seen_depts: set[str] = set()
    for d in dept_rows:
        if d.department_id in seen_depts:
            continue
        seen_depts.add(d.department_id)
        departments.append(
            v1.Department(
                id=d.department_id,
                name=d.department_name or d.department_id,
                mock_id=f"MOCK-WEBHOOK-{d.department_id}",
            )
        )

    cat_rows = db.query(CategoryMaster).order_by(CategoryMaster.category_id.asc()).all()
    categories: List[v1.Category] = [
        v1.Category(
            id=c.category_id,
            label=c.subcategory_name or c.category_name,
            dept=c.department_id,
            days=max(1, int(c.sla_days or 3)),
            priority=(c.default_priority or "MEDIUM").upper(),
            sensitive=bool(c.sensitive),
            hidden=bool(c.identity_hiding),
            auto_ok=bool(c.auto_resolve_eligible) and not (bool(c.sensitive) or bool(c.identity_hiding)),
        )
        for c in cat_rows
    ]

    open_rows = (
        db.query(GrievanceTicket)
        .filter(GrievanceTicket.status.notin_(["RESOLVED", "AUTO_RESOLVED", "CLOSED"]))
        .order_by(GrievanceTicket.grievance_id.asc())
        .all()
    )
    open_cases: List[v1.OpenCase] = []
    for t in open_rows:
        submitted = _aware_utc(t.created_at)
        due = _aware_utc(t.sla_deadline) or (submitted + timedelta(days=3))
        if t.citizen_user_id is None:
            continue
        open_cases.append(
            v1.OpenCase(
                id=t.grievance_id,
                citizen=str(t.citizen_user_id),
                submitted=submitted,
                cat=t.category_id,
                taluka=t.taluka or "Nanded",
                locality=t.locality or "Unspecified",
                dept=t.department_id,
                due=due,
                deadline=due,
                lvl=0,
                review=(t.status == "HUMAN_REVIEW"),
                protected=str(t.citizen_contact or "").startswith("HIDDEN:"),
                report=t.masked_text or t.ai_summary or "",
                answers={},
                missing=[],
                remind=None,
            )
        )
    return departments, categories, open_cases
