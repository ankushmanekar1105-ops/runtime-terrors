"""
Automated tests for Extension 06: Recurring Hotspots & Possible Root Causes.

Covers:
- DEMO A: Multiple reports of ONE water leak (Jan 10, 11, 12) -> report_count=3, distinct_incident_count=1, SINGLE_INCIDENT
- DEMO B: Separate leaks over Jan/Apr/Aug with repairs -> distinct_incident_count=3, repair_cycles=2, RECURRING_HOTSPOT, STRONG
- Demo isolation (zero fake rows in production `grievances`)
- Geographic proximity separation & category separation
- Missing GPS uncertainty notes & insufficient-data handling
- Officer review workflow (APPROVE/MODIFY/ASSIGN/COMPLETE/REJECT) + RBAC
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

os.environ["DATABASE_URL"] = f"sqlite:///{(BACKEND_DIR / 'tests' / '_test_ext06.db').as_posix()}"

from app.database import Base, GrievanceTicket, HotspotCluster, SessionLocal, User, engine, init_db_and_load_csvs  # noqa: E402
from app.hotspot_service import analyze_records_into_hotspots  # noqa: E402
from app.main import app  # noqa: E402
from app.security import create_access_token, generate_salt, hash_secret  # noqa: E402


@pytest.fixture()
def ext06_env():
    Base.metadata.drop_all(bind=engine)
    init_db_and_load_csvs()
    db = SessionLocal()
    s1, s2 = generate_salt(), generate_salt()
    cit = User(role="CITIZEN", mobile_number="9333333333", name="Citizen H", taluka="Nanded", salt=s1, password_hash=hash_secret("1234", s1))
    off = User(role="OFFICER", email="ext06.officer@nanded.gov.in", name="Officer H", taluka="Nanded", salt=s2, password_hash=hash_secret("Pass1234!", s2))
    db.add_all([cit, off])
    db.commit()
    db.refresh(cit)
    db.refresh(off)
    tokens = {
        "cit": create_access_token(cit.id, "CITIZEN", cit.mobile_number, cit.name, cit.taluka),
        "off": create_access_token(off.id, "OFFICER", off.email, off.name, off.taluka),
    }
    db.close()
    return TestClient(app), tokens


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_demo_a_single_incident_and_demo_b_recurring_hotspot(ext06_env):
    client, tok = ext06_env

    # Run DEMO A & DEMO B via officer endpoint (offline deterministic mode for CI repeatability)
    r_demo = client.post("/api/officer/hotspots/demo", headers=_h(tok["off"]), json={"scope": "BOTH", "use_ai": False})
    assert r_demo.status_code == 200, r_demo.text
    assert r_demo.json()["synthetic_demo"] is True

    # Confirm zero synthetic rows leaked into production `grievances`
    db = SessionLocal()
    prod_count = db.query(GrievanceTicket).count()
    db.close()
    assert prod_count == 0

    # Verify DEMO A: 3 reports -> 1 distinct incident, SINGLE_INCIDENT
    a_res = client.get("/api/officer/hotspots?scope=DEMO_A", headers=_h(tok["off"])).json()
    assert len(a_res["hotspots"]) == 1
    ha = a_res["hotspots"][0]
    assert ha["pattern_type"] == "SINGLE_INCIDENT"
    assert ha["report_count"] == 3
    assert ha["distinct_incident_count"] == 1
    assert ha["repair_cycles"] == 0
    assert set(ha["case_ids"]) == {"GRV-DEMO-001", "GRV-DEMO-002", "GRV-DEMO-003"}

    # Verify DEMO B: 3 distinct incidents across Jan/Apr/Aug with 2 repair cycles -> RECURRING_HOTSPOT, STRONG
    b_res = client.get("/api/officer/hotspots?scope=DEMO_B", headers=_h(tok["off"])).json()
    assert len(b_res["hotspots"]) == 1
    hb = b_res["hotspots"][0]
    assert hb["pattern_type"] == "RECURRING_HOTSPOT"
    assert hb["report_count"] == 3
    assert hb["distinct_incident_count"] == 3
    assert hb["repair_cycles"] == 2
    assert hb["evidence_strength"] == "STRONG"
    assert hb["evidence_strength_label"] == "Strong evidence of recurrence"
    assert set(hb["case_ids"]) == {"GRV-DEMO-101", "GRV-DEMO-102", "GRV-DEMO-103"}
    assert "not confirmed" in hb["ai_disclaimer"].lower()
    assert len(hb["ai_possible_causes"]) >= 1
    assert "pipeline" in hb["recommendation_text"].lower()

    # Officer review workflow: APPROVE -> ASSIGN -> COMPLETE
    hid = hb["hotspot_id"]
    r_rev = client.patch(
        f"/api/officer/hotspots/{hid}/review",
        headers=_h(tok["off"]),
        json={
            "inspection_status": "ASSIGNED",
            "assigned_inspector": "Water Supply AE",
            "recommendation_text": "Pressure test entire 200m Sample Nagar main line.",
            "officer_notes": "Approved preventive check.",
        },
    )
    assert r_rev.status_code == 200
    assert r_rev.json()["inspection_status"] == "ASSIGNED"
    assert r_rev.json()["assigned_inspector"] == "Water Supply AE"

    r_done = client.patch(
        f"/api/officer/hotspots/{hid}/review",
        headers=_h(tok["off"]),
        json={"inspection_status": "COMPLETED", "inspection_findings": "Corroded elbow joint found and replaced."},
    )
    assert r_done.status_code == 200
    assert r_done.json()["inspection_status"] == "COMPLETED"
    assert "Corroded elbow" in r_done.json()["inspection_findings"]


def test_proximity_category_and_missing_gps_uncertainty():
    # Two water leaks 5 km apart should NOT group together
    far_records = [
        {"grievance_id": "G1", "category_id": "C003", "taluka": "Nanded", "locality": "Area A", "description": "water pipeline leak", "created_at": "2026-01-10T10:00:00Z", "latitude": 19.1383, "longitude": 77.3210, "status": "OPEN"},
        {"grievance_id": "G2", "category_id": "C003", "taluka": "Nanded", "locality": "Area B", "description": "water pipeline leak", "created_at": "2026-05-10T10:00:00Z", "latitude": 19.1883, "longitude": 77.3610, "status": "OPEN"},
    ]
    assert analyze_records_into_hotspots(far_records, enable_ai=False) == []

    # Same location, DIFFERENT categories (pothole vs water leak) should NOT group together
    diff_cat = [
        {"grievance_id": "G3", "category_id": "C001", "taluka": "Nanded", "locality": "Ward 5", "description": "road pothole damage", "created_at": "2026-01-10T10:00:00Z", "latitude": 19.14, "longitude": 77.32, "status": "OPEN"},
        {"grievance_id": "G4", "category_id": "C003", "taluka": "Nanded", "locality": "Ward 5", "description": "water pipeline leak", "created_at": "2026-04-10T10:00:00Z", "latitude": 19.14, "longitude": 77.32, "status": "OPEN"},
    ]
    assert analyze_records_into_hotspots(diff_cat, enable_ai=False) == []

    # Missing GPS falls back to locality match and reports explicit uncertainty note
    no_gps = [
        {"grievance_id": "G5", "category_id": "C008", "taluka": "Nanded", "locality": "Shivaji Nagar", "description": "blocked drainage overflowing near market", "created_at": "2026-02-01T10:00:00Z", "resolved_at": "2026-02-03T10:00:00Z", "status": "RESOLVED", "latitude": None, "longitude": None},
        {"grievance_id": "G6", "category_id": "C008", "taluka": "Nanded", "locality": "Shivaji Nagar", "description": "blocked drainage overflowing again near market", "created_at": "2026-06-01T10:00:00Z", "status": "OPEN", "latitude": None, "longitude": None},
    ]
    res = analyze_records_into_hotspots(no_gps, enable_ai=False)
    assert len(res) == 1
    assert res[0]["pattern_type"] == "RECURRING_HOTSPOT"
    assert res[0]["distinct_incident_count"] == 2
    assert any("GPS coordinates are missing" in u for u in res[0]["uncertainty_notes_json"])


def test_production_analysis_and_rbac(ext06_env):
    client, tok = ext06_env
    # Citizens cannot access officer hotspot routes
    assert client.get("/api/officer/hotspots", headers=_h(tok["cit"])).status_code == 403
    assert client.post("/api/officer/hotspots/demo", headers=_h(tok["cit"]), json={}).status_code == 403

    # Seed 2 real production grievances in same locality across months
    db = SessionLocal()
    db.add_all([
        GrievanceTicket(
            grievance_id="GRV-PROD-1",
            citizen_name="A",
            raw_text="Road pothole reopened near Station Road.",
            masked_text="Road pothole reopened near Station Road.",
            ai_summary="Road pothole near Station Road.",
            category_id="C001",
            department_id="D001",
            department="Public Works Department",
            taluka="Nanded",
            locality="Station Road",
            status="RESOLVED",
            resolution_notes="Patched pothole.",
            created_at=datetime(2026, 1, 5, 10, 0),
            resolved_at=datetime(2026, 1, 9, 10, 0),
        ),
        GrievanceTicket(
            grievance_id="GRV-PROD-2",
            citizen_name="B",
            raw_text="Same stretch pothole appeared again near Station Road.",
            masked_text="Same stretch pothole appeared again near Station Road.",
            ai_summary="Pothole returned near Station Road.",
            category_id="C001",
            department_id="D001",
            department="Public Works Department",
            taluka="Nanded",
            locality="Station Road",
            status="OPEN",
            created_at=datetime(2026, 5, 12, 10, 0),
        ),
    ])
    db.commit()
    db.close()

    r_an = client.post("/api/officer/hotspots/analyze", headers=_h(tok["off"]), json={"use_ai": False})
    assert r_an.status_code == 200
    assert r_an.json()["analyzed_count"] == 1
    hp = r_an.json()["hotspots"][0]
    assert hp["data_scope"] == "PRODUCTION"
    assert hp["pattern_type"] == "RECURRING_HOTSPOT"
    assert hp["repair_cycles"] == 1
    assert set(hp["case_ids"]) == {"GRV-PROD-1", "GRV-PROD-2"}


def test_ward_boundary_hotspot_id_uniqueness_paraphrase_and_review_preservation(ext06_env):
    from app.hotspot_service import _locations_match, persist_hotspots

    # 1. Missing GPS: "Ward 1" must NOT match "Ward 12"
    ok_w, _ = _locations_match(
        {"taluka": "Nanded", "locality": "Ward 1", "latitude": None, "longitude": None},
        {"taluka": "Nanded", "locality": "Ward 12", "latitude": None, "longitude": None},
        1.0,
    )
    assert ok_w is False

    # 2. Same-day paraphrased leak reports at identical GPS merge into 1 incident
    para = [
        {"grievance_id": "P-1", "category_id": "C003", "taluka": "Nanded", "locality": "Market Lane", "description": "Water pipe burst flooding street", "created_at": "2026-01-10T09:00:00Z", "status": "OPEN", "latitude": 19.14, "longitude": 77.32},
        {"grievance_id": "P-2", "category_id": "C003", "taluka": "Nanded", "locality": "Market Lane", "description": "Main line broke leaking heavily", "created_at": "2026-01-10T14:00:00Z", "status": "OPEN", "latitude": 19.14, "longitude": 77.32},
    ]
    rp = analyze_records_into_hotspots(para, enable_ai=False)
    assert len(rp) == 1 and rp[0]["distinct_incident_count"] == 1 and rp[0]["pattern_type"] == "SINGLE_INCIDENT"

    # 3. Two GPS-distinct clusters sharing locality name get UNIQUE hotspot_ids
    col = [
        {"grievance_id": "CA-1", "category_id": "C003", "taluka": "Nanded", "locality": "Station Road", "description": "water leak north", "created_at": "2026-01-05T09:00:00Z", "status": "OPEN", "latitude": 19.1383, "longitude": 77.3210},
        {"grievance_id": "CA-2", "category_id": "C003", "taluka": "Nanded", "locality": "Station Road", "description": "water leak north again", "created_at": "2026-05-05T09:00:00Z", "status": "OPEN", "latitude": 19.1384, "longitude": 77.3211},
        {"grievance_id": "CB-1", "category_id": "C003", "taluka": "Nanded", "locality": "Station Road", "description": "water leak south", "created_at": "2026-01-10T09:00:00Z", "status": "OPEN", "latitude": 19.1883, "longitude": 77.3710},
        {"grievance_id": "CB-2", "category_id": "C003", "taluka": "Nanded", "locality": "Station Road", "description": "water leak south again", "created_at": "2026-05-10T09:00:00Z", "status": "OPEN", "latitude": 19.1884, "longitude": 77.3711},
    ]
    rc = analyze_records_into_hotspots(col, enable_ai=False)
    assert len(rc) == 2
    assert len({x["hotspot_id"] for x in rc}) == 2

    # 4. Officer-modified recommendation survives re-analysis upsert
    db = SessionLocal()
    saved = persist_hotspots(db, rc, data_scope="PRODUCTION")
    target = saved[0]
    target.inspection_status = "MODIFIED"
    target.recommendation_text = "Custom officer recommendation kept."
    db.commit()
    resaved = persist_hotspots(db, rc, data_scope="PRODUCTION")
    kept = [x for x in resaved if x.hotspot_id == target.hotspot_id][0]
    assert kept.recommendation_text == "Custom officer recommendation kept."
    db.close()
