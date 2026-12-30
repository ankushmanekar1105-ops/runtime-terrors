"""Single-chain policy snapshot lifecycle checks (V1 -> V2 -> invalid_V3 -> V3 -> V4).

Verifies:
- Single backend/app, frontend/, database engine, auth system, and Alembic chain.
- Zero duplicate versioned folders, models, or routes for V1-V4.
- Sequential atomic policy validation (V2 -> V3 -> V4) with all 4 invalid_V3/* rejected
  while V2 stays active.
- Re-evaluation of open grievances (incl. C001/Nanded) preserves original ID, submitted
  timestamp, evidence, and completed history; narrows V4 affected_sites (1..500 -> 1..100).
- Content-digest replay is an idempotent no-op.
"""
from __future__ import annotations

import os
import sys
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import tempfile as _tempfile
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tempfile.mkdtemp(prefix='rt_pl_'), 'pl.db').as_posix()}"
os.environ.setdefault("GEMINI_API_KEY", "")
os.environ.setdefault("LANGFUSE_PUBLIC_KEY", "")
os.environ.setdefault("LANGFUSE_SECRET_KEY", "")
os.environ.setdefault("BCRYPT_ROUNDS", "4")

import pytest  # noqa: E402
try:
    from alembic.config import Config  # type: ignore  # noqa: E402
    from alembic.script import ScriptDirectory  # type: ignore  # noqa: E402
except ImportError:  # pragma: no cover
    Config = None  # type: ignore
    ScriptDirectory = None  # type: ignore

from app.extensions import policy  # noqa: E402
from app.main import app  # noqa: E402

ARCHIVE = ROOT / "data" / "docs" / "2026-52" / "HackFusion_Policy_Updates.zip"


def _bundle(z: zipfile.ZipFile, v: int, bad_master: str | None = None) -> list[bytes]:
    return [
        z.read(bad_master if (bad_master and i == 2) else f"V{v}/{name}.csv")
        for i, name in enumerate(policy.FILES)
    ]


@pytest.mark.skipif(Config is None, reason="alembic package not installed in this venv")
def test_single_backend_frontend_engine_and_migration_chain():
    # Single Alembic head descending linearly 0001 -> ... -> 0008
    cfg = Config(str(ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "backend" / "alembic"))
    sd = ScriptDirectory.from_config(cfg)
    assert sd.get_heads() == ["0008_global_supervisor_routing"]
    assert [r.revision for r in sd.walk_revisions()] == [
        "0008_global_supervisor_routing",
        "0007_complaint_translation",
        "0006_hf_unified_consolidation",
        "0005_widen_mfa_secret",
        "0004_policy_admin_snapshots",
        "0003_immutable_policy_snapshots",
        "0002_accounts_and_media",
        "0001_hf_extensions",
    ]

    # No duplicate versioned source directories under backend/app or frontend
    for base in (ROOT / "backend" / "app", ROOT / "frontend"):
        for d in base.rglob("*"):
            if d.is_dir() and "__pycache__" not in d.parts:
                assert d.name.lower() not in {"v1", "v2", "v3", "v4"}, f"Unexpected version dir: {d}"

    # Zero duplicate effective (method, path) pairs or operation_ids
    pairs, op_ids = [], []

    def walk(routes, prefix=""):
        for r in routes:
            p = prefix + getattr(r, "path", "")
            if hasattr(r, "routes"):
                walk(r.routes, p)
            elif hasattr(r, "methods"):
                for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                    pairs.append((m, p))
                    if getattr(r, "operation_id", None):
                        op_ids.append(r.operation_id)

    walk(app.routes)
    assert [k for k, v in Counter(pairs).items() if v > 1] == []
    assert [k for k, v in Counter(op_ids).items() if v > 1] == []


def test_sequential_v2_v3_v4_activation_rejection_and_case_preservation():
    z = zipfile.ZipFile(ARCHIVE)
    submitted = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)

    # Simulated single-record grievance store preserving immutable ID, submitted, evidence & history
    active_v = 1
    seen_digests: dict[int, str] = {1: "v1-seed-digest"}
    open_case = {
        "id": "GRV-2026-0001",
        "submitted": submitted,
        "cat": "C001",
        "taluka": "Nanded",
        "dept": "D001",
        "due": submitted + timedelta(days=5),
        "answers": {"landmark": "Clock Tower", "affected_sites": 150},
        "evidence": [{"id": "EVD-1", "decision": "APPROVED"}],
        "history": [{"v": 1, "event": "SUBMITTED"}],
        "state": "OPEN",
    }
    closed_case = {
        "id": "GRV-2026-0000",
        "submitted": submitted - timedelta(days=10),
        "v": 1,
        "dept": "D001",
        "state": "RESOLVED",
        "evidence": [{"id": "EVD-0", "decision": "APPROVED"}],
    }

    def try_activate(target_v: int, bad_master: str | None = None):
        nonlocal active_v
        parsed, errors = policy.parse(target_v, _bundle(z, target_v, bad_master=bad_master))
        if errors:
            return False, errors  # Atomic reject; active_v & cases unchanged
        digest, tables = parsed
        if seen_digests.get(target_v) == digest:
            return True, "noop"
        assert target_v == active_v + 1, f"Non-sequential activation {active_v} -> {target_v}"
        seen_digests[target_v] = digest
        active_v = target_v
        # Re-evaluate ONLY open cases preserving original ID, submitted, evidence & history
        if open_case["state"] == "OPEN":
            ev = policy.evaluate(tables, open_case["cat"], open_case["taluka"], open_case["submitted"], open_case["answers"])
            open_case["v"] = target_v
            open_case["dept"] = ev["dept"]
            open_case["due"] = ev["due"]
            open_case["missing"] = ev["missing"]
            open_case["review"] = ev["review"]
            open_case["history"].append({"v": target_v, "event": "POLICY_REEVALUATED"})
        return True, tables

    # V1 -> V2
    ok, _ = try_activate(2)
    assert ok and active_v == 2
    assert open_case["id"] == "GRV-2026-0001"
    assert open_case["submitted"] == submitted
    assert open_case["dept"] == "D021"
    assert (open_case["due"] - submitted).days == 4
    assert open_case["missing"] == []
    assert open_case["evidence"] == [{"id": "EVD-1", "decision": "APPROVED"}]
    assert closed_case["v"] == 1 and closed_case["dept"] == "D001"

    # All 4 invalid_V3/* snapshots rejected atomically; V2 stays active!
    invalid_files = sorted(n for n in z.namelist() if n.startswith("invalid_V3/"))
    assert len(invalid_files) == 4
    for bad in invalid_files:
        ok, errs = try_activate(3, bad_master=bad)
        assert not ok and errs
        assert active_v == 2
        assert open_case["v"] == 2 and (open_case["due"] - submitted).days == 4

    # Valid V3 activates; replay is idempotent no-op
    ok, t3 = try_activate(3)
    assert ok and active_v == 3
    assert t3[1]["affected_sites"]["rule"] == "1..500"
    assert t3[2]["C001"]["mode"] == "before_after"
    assert open_case["dept"] == "D021" and (open_case["due"] - submitted).days == 2
    assert open_case["missing"] == ["access_blocked"]
    ok_rep, status_rep = try_activate(3)
    assert ok_rep and status_rep == "noop"

    # Valid V4 activates; affected_sites narrowed 1..500 -> 1..100; escalation_hours 12|6
    ok, t4 = try_activate(4)
    assert ok and active_v == 4
    assert t4[1]["affected_sites"]["rule"] == "1..100"
    assert (t4[2]["C001"]["sup"], t4[2]["C001"]["sen"]) == (12, 6)
    assert open_case["id"] == "GRV-2026-0001"
    assert open_case["submitted"] == submitted
    assert (open_case["due"] - submitted).days == 3
    assert open_case["missing"] == ["access_blocked", "days_seen"]
    assert len(open_case["history"]) == 4  # V1 submitted + V2/V3/V4 reevaluations
    assert closed_case["v"] == 1 and closed_case["state"] == "RESOLVED"
    z.close()


def test_policy_admin_dashboard_api_end_to_end_and_demo_reset():
    """Verify live FastAPI Policy Admin endpoints + isolated demo reset preserving originals."""
    import tempfile
    from fastapi.testclient import TestClient
    from app.database import AuditLog, EvidenceSubmission, GrievanceTicket, SessionLocal, User
    from app.manage import bootstrap_admin
    from app.security import compute_totp, create_access_token

    tmp = tempfile.mkdtemp(prefix="rt_pa_")
    prev_db = os.environ.get("DATABASE_URL")
    prev_reset = os.environ.get("HF_DEMO_RESET")
    os.environ["DATABASE_URL"] = f"sqlite:///{Path(tmp, 'pa.db').as_posix()}"
    os.environ["HF_DEMO_RESET"] = "0"
    os.environ["BCRYPT_ROUNDS"] = "4"

    # Re-bind isolated SQLite engine cleanly for this test
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    import app.database as db_mod
    import app.main as main_mod
    import app.manage as manage_mod

    old_engine, old_sl, old_sqlite = db_mod.engine, db_mod.SessionLocal, db_mod.IS_SQLITE
    test_engine = create_engine(os.environ["DATABASE_URL"], connect_args={"check_same_thread": False}, future=True)
    test_sl = sessionmaker(bind=test_engine, autocommit=False, autoflush=False, future=True)
    for mod in (db_mod, main_mod, manage_mod):
        if hasattr(mod, "engine"):
            mod.engine = test_engine
        if hasattr(mod, "SessionLocal"):
            mod.SessionLocal = test_sl
        if hasattr(mod, "IS_SQLITE"):
            mod.IS_SQLITE = True

    try:
        db_mod.init_db_and_load_csvs()
        boot = bootstrap_admin(
            email="pa@nanded.gov.in",
            name="PA",
            password="PolicyAdminPassword!1",
            operator="test-op",
            district="Nanded",
        )
        with TestClient(app) as client:
            r = client.post(
                "/api/auth/login",
                json={"identifier": "pa@nanded.gov.in", "secret": "PolicyAdminPassword!1", "totp_code": compute_totp(boot["mfa_secret"])},
            )
            assert r.status_code == 200
            pa_hdr = {"Authorization": f"Bearer {r.json()['access_token']}"}

            # Seed one citizen + one open C001/Nanded ticket + evidence + audit log
            db = test_sl()
            cit = db.query(User).filter(User.role == "CITIZEN").first()
            cit_id, cit_name = cit.id, cit.name
            orig_ts = datetime(2026, 12, 29, 9, 30, 0)
            tk = GrievanceTicket(
                grievance_id="GRV-DEMO-0001",
                citizen_user_id=cit_id,
                citizen_name=cit_name,
                citizen_contact="9876543210",
                raw_text="SECRET_RAW_PII_TEXT pothole",
                masked_text="pothole",
                ai_summary="Pothole",
                category_id="C001",
                department_id="D001",
                department="Public Works Department",
                taluka="Nanded",
                locality="Town",
                status="OPEN",
                policy_version="V1",
                created_at=orig_ts,
                updated_at=orig_ts,
            )
            ev = EvidenceSubmission(
                evidence_id="EVD-DEMO-1",
                grievance_id="GRV-DEMO-0001",
                submitted_by_user_id=boot["user_id"],
                repair_cycle=1,
                evidence_mode="officer_note",
                work_note="Preserved evidence",
                review_decision="PENDING",
                ai_assessment_status="NOT_RUN",
            )
            db.add_all([tk, ev, AuditLog(grievance_id="GRV-DEMO-0001", action_type="SUBMITTED", actor="CITIZEN_PORTAL", reasoning="Initial")])
            db.commit()
            db.close()

            # Non-admin denied
            cit_tok = create_access_token(cit_id, "CITIZEN", "9876543210", cit_name, "Nanded")
            assert client.get("/api/admin/policy-versions", headers={"Authorization": f"Bearer {cit_tok}"}).status_code == 403

            z = zipfile.ZipFile(ARCHIVE)
            def files_for(v, bad=None):
                return {name: (f"{name}.csv", z.read(bad if (bad and i == 2) else f"V{v}/{name}.csv"), "text/csv") for i, name in enumerate(policy.FILES)}

            # List versions seeds V1
            r = client.get("/api/admin/policy-versions", headers=pa_hdr)
            assert r.status_code == 200 and r.json()["active_version"] == "V1"

            # Out-of-order V3 blocked (409)
            assert client.post("/api/admin/policy-versions/activate", files=files_for(3), data={"version_id": "V3"}, headers=pa_hdr).status_code == 409

            # Dry-run validate V2 succeeds without changing active version
            val = client.post("/api/admin/policy-versions/validate", files=files_for(2), data={"version_id": "V2"}, headers=pa_hdr)
            assert val.status_code == 200 and val.json()["valid"] is True
            assert client.get("/api/admin/policy-versions", headers=pa_hdr).json()["active_version"] == "V1"

            # Activate V2 atomically
            act2 = client.post("/api/admin/policy-versions/activate", files=files_for(2), data={"version_id": "V2"}, headers=pa_hdr)
            assert act2.status_code == 200 and act2.json()["active_version"] == "V2" and act2.json()["affected_count"] == 1

            # Reject invalid_V3/unsafe_closure.csv -> V2 stays active & rejection logged
            bad = client.post("/api/admin/policy-versions/activate", files=files_for(3, "invalid_V3/unsafe_closure.csv"), data={"version_id": "V3"}, headers=pa_hdr)
            assert bad.status_code == 422
            ver_state = client.get("/api/admin/policy-versions", headers=pa_hdr).json()
            assert ver_state["active_version"] == "V2" and len(ver_state["rejections"]) == 1

            # Activate V3 (replay no-op) then V4
            assert client.post("/api/admin/policy-versions/activate", files=files_for(3), data={"version_id": "V3"}, headers=pa_hdr).status_code == 200
            assert client.post("/api/admin/policy-versions/activate", files=files_for(3), data={"version_id": "V3"}, headers=pa_hdr).json()["noop"] is True
            assert client.post("/api/admin/policy-versions/activate", files=files_for(4), data={"version_id": "V4"}, headers=pa_hdr).status_code == 200

            # Preview & compare (V3 -> V4 narrows affected_sites 1..500 -> 1..100)
            pv = client.get("/api/admin/policy-versions/V1", headers=pa_hdr)
            assert pv.status_code == 200 and pv.json()["read_only"] is True
            cmp = client.get("/api/admin/policy-versions/compare?from_v=V3&to_v=V4", headers=pa_hdr)
            assert cmp.status_code == 200
            af_diff = [ch for ch in cmp.json()["fields"]["changed"] if ch["key"] == "affected_sites"][0]
            assert af_diff["from"]["rule"] == "1..500" and af_diff["to"]["rule"] == "1..100"

            # Affected grievance report exposes zero raw complaint text/PII
            imp = client.get("/api/admin/policy-versions/V2/impact", headers=pa_hdr)
            assert imp.status_code == 200 and imp.json()["total_affected"] == 1
            assert "SECRET_RAW_PII_TEXT" not in imp.text and "9876543210" not in imp.text
            assert imp.json()["cases"][0]["evidence_count"] == 1
            assert imp.json()["cases"][0]["audit_count"] >= 4

            # Demo reset denied without HF_DEMO_RESET=1
            assert client.post("/api/admin/policy-versions/demo-reset", json={"confirm": "RESET_DEMO_POLICY"}, headers=pa_hdr).status_code == 403

            # Enable isolated demo reset -> back to V1 preserving ID, timestamp, evidence, audit history!
            os.environ["HF_DEMO_RESET"] = "1"
            rst = client.post("/api/admin/policy-versions/demo-reset", json={"confirm": "RESET_DEMO_POLICY"}, headers=pa_hdr)
            assert rst.status_code == 200 and rst.json()["active_version"] == "V1"
            db = test_sl()
            tk_after = db.query(GrievanceTicket).filter(GrievanceTicket.grievance_id == "GRV-DEMO-0001").first()
            assert tk_after.created_at == orig_ts
            assert db.query(EvidenceSubmission).filter(EvidenceSubmission.grievance_id == "GRV-DEMO-0001").count() == 1
            assert db.query(AuditLog).filter(AuditLog.grievance_id == "GRV-DEMO-0001").count() >= 5  # history preserved + DEMO_RESET_TO_V1
            db.close()

            # Replay V2 cleanly after reset, then test missing-field prompting, JSON type checks, and V4 narrowing!
            assert client.post("/api/admin/policy-versions/activate", files=files_for(2), data={"version_id": "V2"}, headers=pa_hdr).status_code == 200
            cit_hdr = {"Authorization": f"Bearer {cit_tok}"}

            # policy_cases.csv in zip must NEVER be imported as policy or history
            assert "V2/policy_cases.csv" in z.namelist()
            db = test_sl()
            assert db.query(GrievanceTicket).count() == 1
            db.close()

            # Protected / non-auto-resolve category review cannot be weakened even when local_rules require_review=False
            _, t2 = policy.parse(2, [z.read(f"V2/{name}.csv") for name in policy.FILES])[0]
            t2[3][("C030", "Nanded")] = {"dept": t2[2]["C030"]["dept"], "days": 1, "review": False}
            ev_prot = policy.evaluate(t2, "C030", "Nanded", orig_ts, {})
            assert ev_prot["review"] is True and ev_prot["protected"] is True
            # Also verify auto_ok=False forces review=True even when local_rules require_review=False
            non_auto_cid = next(k for k, v in t2[2].items() if not v["auto_ok"] and not v["sensitive"] and not v["hidden"])
            t2[3][(non_auto_cid, "Nanded")] = {"dept": t2[2][non_auto_cid]["dept"], "days": 1, "review": False}
            ev_non_auto = policy.evaluate(t2, non_auto_cid, "Nanded", orig_ts, {})
            assert ev_non_auto["review"] is True

            # Activate V3 -> GRV-DEMO-0001 (C001) now requires landmark + access_blocked
            assert client.post("/api/admin/policy-versions/activate", files=files_for(3), data={"version_id": "V3"}, headers=pa_hdr).status_code == 200
            det_v3 = client.get("/api/grievances/GRV-DEMO-0001", headers=cit_hdr).json()
            assert set(det_v3["missing_fields"]) == {"landmark", "access_blocked"}

            # Reject bad types / unrequested field cleanly (422) without leaking PII
            assert client.patch("/api/grievances/GRV-DEMO-0001/answers", json={"answers": {"access_blocked": "yes"}}, headers=cit_hdr).status_code == 422
            assert client.patch("/api/grievances/GRV-DEMO-0001/answers", json={"answers": {"landmark": "   "}}, headers=cit_hdr).status_code == 422
            assert client.patch("/api/grievances/GRV-DEMO-0001/answers", json={"answers": {"unknown_x": 1}}, headers=cit_hdr).status_code == 422

            # Submit valid missing answers (text + bool) -> missing_fields clears!
            ok_ans = client.patch(
                "/api/grievances/GRV-DEMO-0001/answers",
                json={"answers": {"landmark": "Clock Tower", "access_blocked": True}},
                headers=cit_hdr,
            )
            assert ok_ans.status_code == 200 and ok_ans.json()["missing_fields"] == []

            # Submit a V3 C002 ticket with affected_sites=150 (valid under V3 1..500); verify integer & enum checks
            assert client.post("/api/grievances/submit", headers=cit_hdr, json={
                "raw_text": "Broken footpath near bus stand", "category_id": "C002",
                "department": "Public Works Department", "taluka": "Nanded",
                "summary": "Broken footpath", "answers": {"affected_sites": "150"},
            }).status_code == 422
            assert client.post("/api/grievances/submit", headers=cit_hdr, json={
                "raw_text": "Broken footpath near bus stand", "category_id": "C002",
                "department": "Public Works Department", "taluka": "Nanded",
                "summary": "Broken footpath", "answers": {"affected_sites": 150, "impact": "invalid_enum"},
            }).status_code == 422
            sub_c2 = client.post("/api/grievances/submit", headers=cit_hdr, json={
                "raw_text": "Broken footpath near bus stand", "category_id": "C002",
                "department": "Public Works Department", "taluka": "Nanded",
                "summary": "Broken footpath", "answers": {"affected_sites": 150, "impact": "street", "access_blocked": False},
            })
            assert sub_c2.status_code == 201
            gid_c2 = sub_c2.json()["grievance_id"]

            # Activate V4 -> C001 prompts ONLY days_seen; C002 (150 outside V4 1..100) flags affected_sites!
            assert client.post("/api/admin/policy-versions/activate", files=files_for(4), data={"version_id": "V4"}, headers=pa_hdr).status_code == 200
            det_v4 = client.get("/api/grievances/GRV-DEMO-0001", headers=cit_hdr).json()
            assert det_v4["missing_fields"] == ["days_seen"]
            det_c2 = client.get(f"/api/grievances/{gid_c2}", headers=cit_hdr).json()
            assert "affected_sites" in det_c2["missing_fields"]
            assert client.patch(f"/api/grievances/{gid_c2}/answers", json={"answers": {"affected_sites": 999}}, headers=cit_hdr).status_code == 422
            assert client.patch(f"/api/grievances/{gid_c2}/answers", json={"answers": {"affected_sites": 40}}, headers=cit_hdr).status_code == 200
            z.close()
    finally:
        test_engine.dispose()
        for mod in (db_mod, main_mod, manage_mod):
            if hasattr(mod, "engine"):
                mod.engine = old_engine
            if hasattr(mod, "SessionLocal"):
                mod.SessionLocal = old_sl
            if hasattr(mod, "IS_SQLITE"):
                mod.IS_SQLITE = old_sqlite
        if prev_db is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db
        if prev_reset is None:
            os.environ.pop("HF_DEMO_RESET", None)
        else:
            os.environ["HF_DEMO_RESET"] = prev_reset
