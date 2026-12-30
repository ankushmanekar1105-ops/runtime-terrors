"""Unified host <-> `hf` authoritative schema bridge (single policy & case service).

Contains:
- `build_v1_import_payload(db)`: Read-only ORM -> `extensions.v1` mapper (preserved).
- `backfill_public_grievances_to_hf(db, actor_uid)`: Idempotent migration/backfill of all
  308 original `public.grievances` into `hf.cases` + `hf.private_reports` + `hf.events`
  (never reopens RESOLVED cases, never creates fake outbox notifications, marks 7
  synthetic test cases as `SYNTHETIC_TEST`, and backfills missing `private_reports`).
- Unified `hf` policy read helpers (`hf_get_policy_overview`, `hf_preview_policy`,
  `hf_compare_policy`, `hf_policy_impact`) so host `/api/admin/policy-versions/*` and
  `/extensions/api/admin/policy-versions/*` share ONE policy authority (`hf.versions` +
  `hf.config`).
- Unified case write/sync helpers (`hf_sync_new_host_grievance`, `hf_record_host_dispute`,
  `hf_record_host_status`, `hf_get_case_snapshot`) so host `/api/*` and `/extensions/api/*`
  operate on consistent records under the same `grievance_id`.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import CategoryMaster, DepartmentDirectory, GrievanceTicket, User
from app.extensions import v1

LEGACY_UNATTRIBUTED_UID = "legacy-unattributed"
SYNTHETIC_CASE_IDS = (
    "SYNTH-BURST-0",
    "SYNTH-BURST-1",
    "SYNTH-RECUR-0",
    "SYNTH-RECUR-1",
    "SYNTH-URGENT-SILENT",
    "V1-NANDED-001",
    "95213151-adf2-4d4c-b32a-de1a9b952a0f",
)


def _aware_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    a = _aware_utc(dt)
    return a.isoformat().replace("+00:00", "Z") if a else None


def build_v1_import_payload(
    db: Session,
) -> Tuple[List[v1.Department], List[v1.Category], List[v1.OpenCase]]:
    """Normalize existing host open rows into validated `extensions.v1` records."""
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


def backfill_public_grievances_to_hf(db: Session, *, actor_uid: str) -> Dict[str, int]:
    """Idempotently backfill all original `public.grievances` into `hf.cases`.

    - Marks synthetic fixtures explicitly as `source_origin='SYNTHETIC_TEST'`.
    - Backfills missing `hf.private_reports` rows for existing synthetic cases.
    - Preserves original `grievance_id`, `submitted`, `due`, `review`, `protected`,
      and `RESOLVED` state (never reopens resolved cases!).
    - Uses disabled sentinel `legacy-unattributed` for historical rows with NULL
      `citizen_user_id` (never fabricates ownership under a real citizen).
    - Uses `UNIQUE(cid, trigger_key)` with `ON CONFLICT DO NOTHING` and inserts NO
      fake `hf.outbox` notifications for historical imports.
    """
    # 1. Disabled sentinel principal for unattributed historical rows
    db.execute(
        text(
            "INSERT INTO hf.principal (uid, kind, dept, taluka, enabled) "
            "VALUES (:uid, 'CITIZEN', NULL, NULL, false) ON CONFLICT (uid) DO NOTHING"
        ),
        {"uid": LEGACY_UNATTRIBUTED_UID},
    )

    # 2. Ensure actor exists (fall back to disabled sentinel if caller passed missing id)
    has_actor = db.execute(
        text("SELECT 1 FROM hf.principal WHERE uid = :uid"), {"uid": str(actor_uid)}
    ).first()
    eff_actor = str(actor_uid) if has_actor else LEGACY_UNATTRIBUTED_UID

    # 3. Tag synthetic test fixtures and repair their missing private_reports rows
    synth_tagged = 0
    synth_reports_fixed = 0
    for sid in SYNTHETIC_CASE_IDS:
        r = db.execute(
            text("UPDATE hf.cases SET source_origin = 'SYNTHETIC_TEST' WHERE id = :id AND source_origin <> 'SYNTHETIC_TEST'"),
            {"id": sid},
        )
        synth_tagged += int(r.rowcount or 0)
        exists_case = db.execute(text("SELECT 1 FROM hf.cases WHERE id = :id"), {"id": sid}).first()
        if exists_case:
            ins_pr = db.execute(
                text(
                    "INSERT INTO hf.private_reports (cid, report, answers) "
                    "VALUES (:cid, :report, CAST(:answers AS jsonb)) ON CONFLICT (cid) DO NOTHING"
                ),
                {"cid": sid, "report": f"Synthetic integration test fixture ({sid})", "answers": "{}"},
            )
            synth_reports_fixed += int(ins_pr.rowcount or 0)

    # 4. Sync all real citizen accounts referenced by public.grievances
    cat_protected = {
        r[0]: bool(r[1] or r[2])
        for r in db.execute(
            text("SELECT id, sensitive, hidden FROM hf.categories WHERE v = 1")
        ).fetchall()
    }
    cit_ids = [
        r[0]
        for r in db.execute(
            text("SELECT DISTINCT citizen_user_id FROM public.grievances WHERE citizen_user_id IS NOT NULL")
        ).fetchall()
    ]
    for cid in cit_ids:
        u = db.query(User).filter(User.id == cid).first()
        if u:
            db.execute(
                text(
                    "INSERT INTO hf.principal (uid, kind, dept, taluka, enabled) "
                    "VALUES (:uid, 'CITIZEN', NULL, NULL, :en) ON CONFLICT (uid) DO NOTHING"
                ),
                {"uid": str(u.id), "en": bool(u.is_active and u.is_verified)},
            )

    # 5. Backfill all 308 public.grievances cleanly
    tickets = db.query(GrievanceTicket).order_by(GrievanceTicket.grievance_id.asc()).all()
    cases_inserted = 0
    reports_inserted = 0
    events_inserted = 0
    resolved_preserved = 0
    open_imported = 0
    review_imported = 0

    for t in tickets:
        submitted = _aware_utc(t.created_at) or datetime.now(timezone.utc)
        due = _aware_utc(t.sla_deadline) or (submitted + timedelta(days=3))
        is_resolved = (t.status or "").upper() in ("RESOLVED", "AUTO_RESOLVED", "CLOSED")
        state = "RESOLVED" if is_resolved else "OPEN"
        resolved_at = (_aware_utc(t.updated_at) or submitted) if is_resolved else None
        is_protected = bool(cat_protected.get(t.category_id, False)) or str(t.citizen_contact or "").startswith("HIDDEN:")
        is_review = is_protected or (t.status or "").upper() == "HUMAN_REVIEW"
        citizen_uid = str(t.citizen_user_id) if t.citizen_user_id is not None else LEGACY_UNATTRIBUTED_UID
        retry_uuid = uuid5(NAMESPACE_URL, f"runtime-terrors/v1/{t.grievance_id}")

        rc = db.execute(
            text(
                """
                INSERT INTO hf.cases (
                    id, citizen, retry, fingerprint, submitted, cat, taluka, locality,
                    v, dept, due, deadline, lvl, review, protected, missing, remind,
                    state, rev, cycle, resolved, source_origin, legacy_status, legacy_citizen_name
                ) VALUES (
                    :id, :citizen, :retry, 'legacy-v1-import', :submitted, :cat, :taluka, :locality,
                    1, :dept, :due, :deadline, 0, :review, :protected, ARRAY[]::text[], NULL,
                    :state, 1, 1, :resolved, 'LEGACY_V1', :legacy_status, :legacy_citizen_name
                )
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {
                "id": t.grievance_id,
                "citizen": citizen_uid,
                "retry": retry_uuid,
                "submitted": submitted,
                "cat": t.category_id,
                "taluka": t.taluka or "Nanded",
                "locality": t.locality or "Unspecified",
                "dept": t.department_id,
                "due": due,
                "deadline": None if is_resolved else due,
                "review": is_review,
                "protected": is_protected,
                "state": state,
                "resolved": resolved_at,
                "legacy_status": t.status,
                "legacy_citizen_name": t.citizen_name or "Anonymous Citizen",
            },
        )
        if int(rc.rowcount or 0) > 0:
            cases_inserted += 1
            if is_resolved:
                resolved_preserved += 1
            elif is_review:
                review_imported += 1
            else:
                open_imported += 1

        rp = db.execute(
            text(
                "INSERT INTO hf.private_reports (cid, report, answers) "
                "VALUES (:cid, :report, CAST('{}' AS jsonb)) ON CONFLICT (cid) DO NOTHING"
            ),
            {"cid": t.grievance_id, "report": (t.masked_text if is_protected else (t.raw_text or t.masked_text or ""))[:4000]},
        )
        reports_inserted += int(rp.rowcount or 0)

        ev_kind = "V1_IMPORTED_RESOLVED" if is_resolved else "V1_IMPORTED"
        ev = db.execute(
            text(
                """
                INSERT INTO hf.events (
                    cid, actor, kind, at, v, dept, lvl, deadline, due, rev, trigger_key
                ) VALUES (
                    :cid, :actor, :kind, :at, 1, :dept, 0, :deadline, :due, 1, :tkey
                )
                ON CONFLICT (cid, trigger_key) DO NOTHING
                """
            ),
            {
                "cid": t.grievance_id,
                "actor": eff_actor,
                "kind": ev_kind,
                "at": submitted,
                "dept": t.department_id,
                "deadline": None if is_resolved else due,
                "due": due,
                "tkey": f"v1_import:{t.grievance_id}",
            },
        )
        events_inserted += int(ev.rowcount or 0)

    db.commit()
    return {
        "synth_tagged": synth_tagged,
        "synth_reports_fixed": synth_reports_fixed,
        "cases_inserted": cases_inserted,
        "reports_inserted": reports_inserted,
        "events_inserted": events_inserted,
        "resolved_preserved": resolved_preserved,
        "open_imported": open_imported,
        "review_imported": review_imported,
    }


# --- Unified `hf` Policy Authority Read Helpers ---

def _load_hf_snapshot_dict(db: Session, v: int) -> Dict[str, Any]:
    depts = {
        r[0]: {"name": r[1], "mock_id": r[2]}
        for r in db.execute(text("SELECT id, name, mock_id FROM hf.departments WHERE v = :v ORDER BY id"), {"v": v}).fetchall()
    }
    fields = {
        r[0]: {"prompt": r[1], "kind": r[2], "rule": r[3]}
        for r in db.execute(text("SELECT id, prompt, kind, rule FROM hf.fields WHERE v = :v ORDER BY id"), {"v": v}).fetchall()
    }
    req_map: Dict[str, List[str]] = {}
    for cat_id, fld in db.execute(text("SELECT cat, field FROM hf.required WHERE v = :v ORDER BY cat, field"), {"v": v}).fetchall():
        req_map.setdefault(cat_id, []).append(fld)
    cats = {
        r[0]: {
            "label": r[1],
            "dept": r[2],
            "days": r[3],
            "sensitive": bool(r[4]),
            "hidden": bool(r[5]),
            "auto_ok": bool(r[6]),
            "priority": r[7],
            "mode": r[8],
            "sup": r[9],
            "sen": r[10],
            "required": req_map.get(r[0], []),
        }
        for r in db.execute(
            text("SELECT id, label, dept, days, sensitive, hidden, auto_ok, priority, mode, sup, sen FROM hf.categories WHERE v = :v ORDER BY id"),
            {"v": v},
        ).fetchall()
    }
    local = {
        f"{r[0]}|{r[1]}": {"dept": r[2], "days": r[3], "review": bool(r[4])}
        for r in db.execute(
            text("SELECT cat, taluka, dept, days, review FROM hf.local_rules WHERE v = :v ORDER BY cat, taluka"),
            {"v": v},
        ).fetchall()
    }
    return {"departments": depts, "fields": fields, "categories": cats, "local_rules": local}


def hf_get_policy_overview(db: Session) -> Dict[str, Any]:
    active_v = db.execute(text("SELECT active FROM hf.config WHERE singleton = true")).scalar()
    ver_rows = db.execute(text("SELECT v, digest, activated FROM hf.versions ORDER BY v ASC")).fetchall()
    versions = []
    for v_num, digest, activated in ver_rows:
        counts = db.execute(
            text(
                "SELECT "
                "(SELECT count(*) FROM hf.departments WHERE v=:v), "
                "(SELECT count(*) FROM hf.fields WHERE v=:v), "
                "(SELECT count(*) FROM hf.categories WHERE v=:v), "
                "(SELECT count(*) FROM hf.local_rules WHERE v=:v)"
            ),
            {"v": v_num},
        ).fetchone()
        versions.append(
            {
                "version_id": f"V{v_num}",
                "version_num": v_num,
                "content_digest": digest,
                "is_active": (v_num == active_v),
                "activated_at": _iso(activated),
                "counts": {
                    "departments": counts[0],
                    "fields": counts[1],
                    "categories": counts[2],
                    "local_rules": counts[3],
                },
            }
        )
    rej_rows = db.execute(
        text("SELECT seq, at, detail FROM hf.security_events WHERE kind = 'POLICY_REJECTED' ORDER BY seq DESC LIMIT 100")
    ).fetchall()
    rejections = [
        {
            "id": r[0],
            "version_id": "V?",
            "errors": r[2] if isinstance(r[2], list) else ([r[2]] if r[2] else []),
            "created_at": _iso(r[1]),
        }
        for r in rej_rows
    ]
    return {
        "active_version": f"V{active_v}" if active_v else "V1",
        "authority": "hf.versions",
        "versions": versions,
        "rejections": rejections,
    }


def hf_preview_policy(db: Session, version_id: str) -> Optional[Dict[str, Any]]:
    vid = (version_id or "").strip().upper()
    if len(vid) != 2 or not vid.startswith("V") or not vid[1].isdigit():
        return None
    v_num = int(vid[1])
    row = db.execute(text("SELECT v, digest, activated FROM hf.versions WHERE v = :v"), {"v": v_num}).fetchone()
    if not row:
        return None
    active_v = db.execute(text("SELECT active FROM hf.config WHERE singleton = true")).scalar()
    return {
        "version_id": f"V{row[0]}",
        "version_num": row[0],
        "content_digest": row[1],
        "is_active": (row[0] == active_v),
        "activated_at": _iso(row[2]),
        "read_only": True,
        "authority": "hf.versions",
        "snapshot": _load_hf_snapshot_dict(db, v_num),
    }


def hf_compare_policy(db: Session, from_v: str, to_v: str) -> Optional[Dict[str, Any]]:
    a_obj = hf_preview_policy(db, from_v)
    b_obj = hf_preview_policy(db, to_v)
    if not a_obj or not b_obj:
        return None
    a, b = a_obj["snapshot"], b_obj["snapshot"]

    def diff_map(ma: Dict[str, Any], mb: Dict[str, Any]):
        return {
            "added": sorted(k for k in mb if k not in ma),
            "removed": sorted(k for k in ma if k not in mb),
            "changed": [
                {"key": k, "from": ma[k], "to": mb[k]}
                for k in sorted(set(ma) & set(mb))
                if ma[k] != mb[k]
            ],
        }

    return {
        "from_version": a_obj["version_id"],
        "to_version": b_obj["version_id"],
        "authority": "hf.versions",
        "departments": diff_map(a["departments"], b["departments"]),
        "fields": diff_map(a["fields"], b["fields"]),
        "categories": diff_map(a["categories"], b["categories"]),
        "local_rules": diff_map(a["local_rules"], b["local_rules"]),
    }


def hf_policy_impact(db: Session, version_id: str) -> Dict[str, Any]:
    vid = (version_id or "").strip().upper()
    v_num = int(vid[1]) if (len(vid) == 2 and vid.startswith("V") and vid[1].isdigit()) else -1
    rows = db.execute(
        text(
            """
            SELECT e.cid, c.submitted, e.dept, e.deadline, e.previous_deadline, c.missing, c.review,
                   (SELECT count(*) FROM hf.evidence ev WHERE ev.cid = e.cid),
                   (SELECT count(*) FROM hf.events e2 WHERE e2.cid = e.cid)
            FROM hf.events e
            JOIN hf.cases c ON c.id = e.cid
            WHERE e.kind = 'POLICY_REEVALUATED' AND e.v = :v
            ORDER BY e.seq DESC LIMIT 200
            """
        ),
        {"v": v_num},
    ).fetchall()
    cases = [
        {
            "grievance_id": r[0],
            "original_submitted_at": _iso(r[1]),
            "from_version": f"V{max(1, v_num - 1)}",
            "to_version": vid,
            "old_department": None,
            "new_department": r[2],
            "old_sla_deadline": _iso(r[4]),
            "new_sla_deadline": _iso(r[3]),
            "missing_fields": list(r[5] or []),
            "review_required": bool(r[6]),
            "evidence_count": int(r[7]),
            "audit_count": int(r[8]),
        }
        for r in rows
    ]
    return {"version_id": vid, "authority": "hf.events", "total_affected": len(cases), "cases": cases}


# --- Unified Host <-> `hf.cases` Write/Read Helpers ---

def hf_sync_new_host_grievance(
    db: Session,
    ticket: GrievanceTicket,
    *,
    actor_uid: str,
    raw_report: str,
    answers: Optional[Dict[str, Any]] = None,
) -> Optional[int]:
    """Mirror a new host `/api/grievances/submit` ticket into authoritative `hf.cases` inside same txn."""
    active_v = db.execute(text("SELECT active FROM hf.config WHERE singleton = true")).scalar()
    if active_v is None:
        return None
    # Ensure citizen principal exists
    db.execute(
        text(
            "INSERT INTO hf.principal (uid, kind, dept, taluka, enabled) "
            "VALUES (:uid, 'CITIZEN', NULL, NULL, true) ON CONFLICT (uid) DO NOTHING"
        ),
        {"uid": str(actor_uid)},
    )
    submitted = _aware_utc(ticket.created_at) or datetime.now(timezone.utc)
    due = _aware_utc(ticket.sla_deadline) or (submitted + timedelta(days=3))
    is_protected = str(ticket.citizen_contact or "").startswith("HIDDEN:")
    is_review = is_protected or (ticket.status == "HUMAN_REVIEW")
    retry_uuid = uuid5(NAMESPACE_URL, f"runtime-terrors/host/{ticket.grievance_id}")
    db.execute(
        text(
            """
            INSERT INTO hf.cases (
                id, citizen, retry, fingerprint, submitted, cat, taluka, locality,
                v, dept, due, deadline, lvl, review, protected, missing, remind,
                state, rev, cycle, resolved, source_origin, legacy_status, legacy_citizen_name
            ) VALUES (
                :id, :citizen, :retry, 'host-submit', :submitted, :cat, :taluka, :locality,
                :v, :dept, :due, :deadline, 0, :review, :protected, ARRAY[]::text[], NULL,
                'OPEN', 1, 1, NULL, 'HOST_API', :legacy_status, :legacy_citizen_name
            )
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {
            "id": ticket.grievance_id,
            "citizen": str(actor_uid),
            "retry": retry_uuid,
            "submitted": submitted,
            "cat": ticket.category_id,
            "taluka": ticket.taluka or "Nanded",
            "locality": ticket.locality or "Unspecified",
            "v": active_v,
            "dept": ticket.department_id,
            "due": due,
            "deadline": due,
            "review": is_review,
            "protected": is_protected,
            "legacy_status": ticket.status,
            "legacy_citizen_name": ticket.citizen_name or "Anonymous Citizen",
        },
    )
    db.execute(
        text(
            "INSERT INTO hf.private_reports (cid, report, answers) "
            "VALUES (:cid, :report, CAST(:answers AS jsonb)) ON CONFLICT (cid) DO NOTHING"
        ),
        {"cid": ticket.grievance_id, "report": (raw_report or "")[:4000], "answers": json.dumps(answers or {})},
    )
    db.execute(
        text(
            "INSERT INTO hf.events (cid, actor, kind, at, v, dept, lvl, deadline, due, rev, trigger_key) "
            "VALUES (:cid, :actor, 'SUBMITTED', :at, :v, :dept, 0, :deadline, :due, 1, :tkey) "
            "ON CONFLICT (cid, trigger_key) DO NOTHING"
        ),
        {
            "cid": ticket.grievance_id,
            "actor": str(actor_uid),
            "at": submitted,
            "v": active_v,
            "dept": ticket.department_id,
            "deadline": due,
            "due": due,
            "tkey": f"host_submit:{ticket.grievance_id}",
        },
    )
    return int(active_v)


def hf_get_case_snapshot(db: Session, grievance_id: str) -> Optional[Dict[str, Any]]:
    row = db.execute(
        text(
            "SELECT c.id, c.citizen, c.submitted, c.cat, c.taluka, c.locality, c.v, c.dept, "
            "c.due, c.deadline, c.lvl, c.review, c.protected, c.missing, c.state, c.rev, c.cycle, "
            "c.resolved, c.source_origin, c.legacy_status, c.legacy_citizen_name, p.report "
            "FROM hf.cases c LEFT JOIN hf.private_reports p ON p.cid = c.id WHERE c.id = :id"
        ),
        {"id": grievance_id},
    ).mappings().first()
    if not row:
        return None
    events = [
        {
            "seq": e["seq"],
            "kind": e["kind"],
            "at": _iso(e["at"]),
            "v": e["v"],
            "dept": e["dept"],
            "lvl": e["lvl"],
            "deadline": _iso(e["deadline"]),
            "rev": e["rev"],
        }
        for e in db.execute(
            text("SELECT seq, kind, at, v, dept, lvl, deadline, rev FROM hf.events WHERE cid = :id ORDER BY seq ASC"),
            {"id": grievance_id},
        ).mappings().all()
    ]
    out = dict(row)
    out["events"] = events
    return out
