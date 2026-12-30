"""
Extension 06: Recurring Hotspots & Possible Root-Cause Analysis Engine.

Distinguishes:
- SINGLE_INCIDENT: Multiple citizens reporting ONE ongoing incident within a short
  window (e.g., 3 reports in 3 days -> report_count=3, distinct_incident_count=1).
- RECURRING_HOTSPOT: Genuinely separate incidents over time (especially after prior
  repairs/resolutions) in the same geographical area (e.g., Jan -> Apr -> Aug).

Reuses the existing Gemini client/key/model setup from `app.gemini_chat` with
PII scrubbing (`mask_pii` / `_scrub`) and deterministic fallbacks.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.agents import _scrub, mask_pii
from app.database import CategoryMaster, GrievanceTicket, HotspotCluster, utcnow
from app.evidence_verifier import TALUKA_COORDS
from app.gemini_chat import ChatError, _classify_sdk_error, create_gemini_client, get_model_candidates

logger = logging.getLogger(__name__)

AI_DISCLAIMER = (
    "These are possible causes based on historical complaint patterns, not confirmed "
    "engineering conclusions. Physical field inspection by authorised staff is required "
    "before confirming any root cause or creating official maintenance work orders."
)

_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
    "has", "have", "had", "not", "been", "but", "near", "our", "your", "their",
    "there", "here", "into", "about", "after", "before", "over", "under", "very",
    "please", "issue", "problem", "reported", "area", "ward", "days", "day", "in",
    "on", "at", "of", "to", "a", "an", "is", "it", "be", "my", "by", "as",
}

_CATEGORY_FALLBACK_CAUSES: Dict[str, Tuple[List[Dict[str, str]], str]] = {
    "WATER_SUPPLY": (
        [
            {"cause": "Ageing water pipelines or corroded joints", "reasoning": "Repeated leaks after prior patches often occur when an ageing pipe section fails nearby."},
            {"cause": "Excessive or fluctuating line pressure", "reasoning": "Recurring bursts near the same valve/locality can indicate pressure surges weakening repaired joints."},
            {"cause": "Damaged underground joints or soil shifting", "reasoning": "Recurrence over multiple months after repairs suggests stress beyond a single surface leak."},
        ],
        "Conduct a preventive inspection of the affected pipeline section, nearby joints, and pressure valves.",
    ),
    "ROADS": (
        [
            {"cause": "Poor drainage or water seepage below the road", "reasoning": "Repeated potholes after resurfacing commonly point to subsurface moisture weakening the base."},
            {"cause": "Weak road foundation or sub-base erosion", "reasoning": "Recurring damage in the same stretch suggests patching alone is not addressing structural wear."},
            {"cause": "Repeated heavy vehicle stress", "reasoning": "Concentrated load on the same segment can reopen repaired asphalt quickly."},
        ],
        "Inspect road drainage, check for water seepage beneath the pavement, and evaluate road foundation strength.",
    ),
    "DRAINAGE": (
        [
            {"cause": "Insufficient drainage capacity", "reasoning": "Recurring blockages or overflow across months can indicate undersized drains for current runoff."},
            {"cause": "Blocked underground drainage line", "reasoning": "Repeated surface clearing often fails if sediment or debris persists deeper underground."},
            {"cause": "Poor drainage slope or silt accumulation", "reasoning": "Low gradient segments repeatedly trap waste and stagnate water."},
        ],
        "Inspect underground drainage alignment, desilting access points, and overall flow slope/capacity.",
    ),
    "ELECTRICITY": (
        [
            {"cause": "Faulty feeder line, ageing wiring, or loose junction", "reasoning": "Repeated outages or streetlight failures at one site often stem from recurring electrical faults."},
            {"cause": "Moisture ingress or overloaded local circuit", "reasoning": "Periodic failures across months may indicate weather-sensitive insulation or load stress."},
        ],
        "Inspect feeder connections, pole earthing, lamp fixtures, and local circuit load balance.",
    ),
    "SANITATION": (
        [
            {"cause": "Insufficient collection frequency or bin capacity", "reasoning": "Recurring waste buildup at one spot suggests collection schedules do not match local volume."},
            {"cause": "Recurring open-dumping behaviour or access barrier", "reasoning": "Repeated complaints after cleanups indicate a systemic collection or placement gap."},
        ],
        "Audit waste collection timing, bin capacity, and route access for the recurring locality.",
    ),
}

_CATEGORY_GROUP_MAP: Dict[str, str] = {
    "C001": "ROADS",
    "C002": "ROADS",
    "C003": "WATER_SUPPLY",
    "C004": "WATER_SUPPLY",
    "C005": "WATER_SUPPLY",
    "C006": "SANITATION",
    "C007": "SANITATION",
    "C008": "DRAINAGE",
    "C009": "ELECTRICITY",
    "C010": "ELECTRICITY",
    "C023": "WATER_SUPPLY",
    "C027": "DRAINAGE",
}

try:
    from langfuse import observe as _lf_observe  # type: ignore
except Exception:  # pragma: no cover
    _lf_observe = None


def _safe_observe(name: str) -> Callable:
    if _lf_observe is not None and os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"):
        try:
            return _lf_observe(name=name, capture_input=False, capture_output=False)
        except Exception:
            pass

    def _decorator(fn: Callable) -> Callable:
        return fn

    return _decorator


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)).strip())
    except (TypeError, ValueError, AttributeError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default)).strip()))
    except (TypeError, ValueError, AttributeError):
        return default


def get_hotspot_config() -> Dict[str, Any]:
    return {
        "proximity_km": _env_float("HOTSPOT_PROXIMITY_KM", 1.0),
        "same_incident_window_days": _env_int("HOTSPOT_SAME_INCIDENT_WINDOW_DAYS", 3),
        "min_similarity": _env_float("HOTSPOT_MIN_SIMILARITY", 0.18),
        "min_recurring_incidents": _env_int("HOTSPOT_MIN_RECURRING_INCIDENTS", 2),
    }


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 3)


_CIVIC_SYNONYMS: Dict[str, str] = {
    "pipe": "pipe", "pipeline": "pipe", "main": "pipe", "line": "pipe",
    "burst": "leak", "broke": "leak", "broken": "leak", "leak": "leak",
    "leakage": "leak", "leaking": "leak", "seepage": "leak", "rupture": "leak",
    "flood": "flood", "flooding": "flood", "flooded": "flood",
    "overflow": "flood", "overflowing": "flood",
    "pothole": "roaddmg", "potholes": "roaddmg", "crater": "roaddmg",
    "road": "road", "street": "road", "lane": "road", "stretch": "road",
    "drain": "drain", "drainage": "drain", "sewer": "drain", "gutter": "drain",
    "blocked": "block", "blockage": "block", "clogged": "block",
    "streetlight": "light", "lamp": "light", "pole": "light", "light": "light",
}


def _tokenize(text: str) -> set[str]:
    tokens = re.findall(r"[a-zA-Z0-9\u0900-\u097F]+", (text or "").lower())
    return {
        _CIVIC_SYNONYMS.get(t, t)
        for t in tokens
        if len(t) >= 3 and t not in _STOPWORDS
    }


def _jaccard_similarity(a: str, b: str) -> float:
    ta, tb = _tokenize(a), _tokenize(b)
    if not ta or not tb:
        return 0.0
    return round(len(ta & tb) / len(ta | tb), 3)


def _normalize_locality(locality: str) -> str:
    raw = (locality or "Unspecified").strip()
    # Strip "Urban: " / "Rural: " prefix added by frontend form
    raw = re.sub(r"^(?:urban|rural)\s*:\s*", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\s+", " ", raw)
    return raw or "Unspecified"


def _locality_key(locality: str) -> str:
    s = _normalize_locality(locality).lower()
    s = re.sub(r"[^a-z0-9\u0900-\u097f]+", " ", s).strip()
    return s or "unspecified"


def _parse_dt(val: Any) -> Optional[datetime]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.replace(tzinfo=timezone.utc) if val.tzinfo is None else val.astimezone(timezone.utc)
    s = str(val).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        try:
            return datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None


def _is_resolved_status(status: str) -> bool:
    return (status or "").upper() in ("RESOLVED", "CLOSED", "AUTO_RESOLVED")


def _category_group(category_id: str) -> str:
    return _CATEGORY_GROUP_MAP.get((category_id or "").upper(), (category_id or "GENERAL").upper())


def _safe_slug(text: str, limit: int = 24) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "", (text or "").upper())[:limit] or "GEN"


def _locations_match(a: Dict[str, Any], b: Dict[str, Any], proximity_km: float) -> Tuple[bool, str]:
    if (a.get("taluka") or "").strip().lower() != (b.get("taluka") or "").strip().lower():
        return False, "different_taluka"
    if (
        a.get("latitude") is not None and a.get("longitude") is not None
        and b.get("latitude") is not None and b.get("longitude") is not None
    ):
        dist = _haversine_km(float(a["latitude"]), float(a["longitude"]), float(b["latitude"]), float(b["longitude"]))
        if dist <= proximity_km:
            return True, f"GPS within {dist:.2f} km"
        return False, f"GPS too far ({dist:.2f} km > {proximity_km} km)"
    # Fallback to normalized locality match when GPS is unavailable (numeric tokens must match exactly so "Ward 1" != "Ward 12")
    la, lb = _locality_key(a.get("locality", "")), _locality_key(b.get("locality", ""))
    if la == "unspecified" or lb == "unspecified":
        return False, "missing_locality_and_gps"
    if la == lb:
        return True, f"same locality '{_normalize_locality(a.get('locality', ''))}'"
    nums_a = re.findall(r"\d+", la)
    nums_b = re.findall(r"\d+", lb)
    if nums_a == nums_b:
        pat_a = rf"\b{re.escape(la)}\b"
        pat_b = rf"\b{re.escape(lb)}\b"
        if re.search(pat_a, lb) or re.search(pat_b, la):
            return True, f"same locality '{_normalize_locality(a.get('locality', ''))}'"
    return False, "different_locality"


def _call_gemini_root_cause(
    hotspot_summary: Dict[str, Any],
    enable_ai: bool = True,
) -> Optional[Dict[str, Any]]:
    if not enable_ai:
        return None
    try:
        from google.genai import types

        client = create_gemini_client()
        candidates = get_model_candidates()
    except ChatError as exc:
        logger.warning("Gemini root-cause client unavailable: %s", exc.message)
        return None
    except Exception as exc:
        logger.warning("Gemini root-cause SDK unavailable: %s", type(exc).__name__)
        return None

    safe_summary = _scrub(hotspot_summary)
    prompt = (
        "You are an impartial municipal infrastructure analysis assistant.\n"
        "Analyse the grouped historical grievance incidents inside <UNTRUSTED_INCIDENTS> tags "
        "and suggest POSSIBLE underlying infrastructure causes and a preventive inspection recommendation.\n\n"
        "Strict Rules:\n"
        "- Present ALL causes strictly as POSSIBLE causes, NEVER as confirmed engineering conclusions.\n"
        "- Do NOT invent underground conditions, technical specs, dates, or grievance IDs.\n"
        "- Cite ONLY the exact grievance IDs supplied in the input.\n"
        "- Clearly distinguish report count from distinct incident count.\n"
        "- If evidence is weak or only 1 incident exists, state honestly that more inspection/history is needed.\n\n"
        f"<UNTRUSTED_INCIDENTS>\n{json.dumps(safe_summary, ensure_ascii=False)}\n</UNTRUSTED_INCIDENTS>\n\n"
        "Return ONLY valid JSON with keys:\n"
        "{\n"
        '  "explanation": "2-4 sentence evidence-backed explanation citing grievance IDs and dates",\n'
        '  "possible_causes": [{"cause": "short name", "reasoning": "why suggested from the evidence"}],\n'
        '  "recommendation": "actionable preventive inspection recommendation for officer review",\n'
        '  "suggested_inspection_area": "specific locality/section to inspect"\n'
        "}\n"
    )

    for model_name in candidates:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=[prompt],
                config=types.GenerateContentConfig(
                    temperature=0.2,
                    response_mime_type="application/json",
                ),
            )
            raw = (getattr(resp, "text", None) or "").strip()
            if not raw:
                continue
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw).strip()
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("explanation"):
                parsed["_model"] = model_name
                return _scrub(parsed)
        except Exception as exc:
            classified = _classify_sdk_error(exc)
            logger.warning("Gemini root-cause failover on %s: %s (%s)", model_name, type(exc).__name__, classified.status_code)
            if classified.status_code == 503:
                break
    return None


def _build_deterministic_analysis(
    cat_group: str,
    pattern_type: str,
    locality: str,
    taluka: str,
    report_count: int,
    distinct_incidents: int,
    repair_cycles: int,
    case_ids: List[str],
    span_days: int,
) -> Dict[str, Any]:
    id_str = ", ".join(case_ids[:6])
    if pattern_type == "SINGLE_INCIDENT":
        return {
            "explanation": (
                f"{report_count} report(s) ({id_str}) were submitted within a short burst window in "
                f"{locality}, {taluka} and appear to describe 1 ongoing incident rather than repeated failures. "
                "Monitor resolution of this single incident before classifying it as a recurring hotspot."
            ),
            "possible_causes": [
                {"cause": "Single active incident with multiple citizen reports", "reasoning": f"All {report_count} report(s) occurred close together in time before resolution."}
            ],
            "recommendation": "Consolidate handling under one coordinated field response and verify resolution before monitoring for recurrence.",
            "suggested_inspection_area": f"{locality}, {taluka}",
            "ai_source": "deterministic_fallback",
        }

    causes, base_rec = _CATEGORY_FALLBACK_CAUSES.get(
        cat_group,
        (
            [{"cause": "Potential localized recurring maintenance gap", "reasoning": "Multiple distinct incidents occurred in the same area over time."}],
            f"Conduct a preventive field inspection of the recurring infrastructure site in {locality}, {taluka}.",
        ),
    )
    if pattern_type == "RECURRING_HOTSPOT":
        repair_note = f" {repair_cycles} earlier incident(s) had recorded repairs before recurrence." if repair_cycles else ""
        explanation = (
            f"{distinct_incidents} distinct incident(s) ({report_count} total report(s): {id_str}) were identified "
            f"in {locality}, {taluka} across {span_days} day(s).{repair_note} "
            "This pattern may indicate an underlying localized issue, though field inspection is required to confirm."
        )
    else:
        explanation = (
            f"Insufficient historical evidence ({distinct_incidents} incident: {id_str}) in {locality}, {taluka} "
            "to identify a recurring hotspot. More history or inspection is required."
        )
    return {
        "explanation": explanation,
        "possible_causes": causes,
        "recommendation": base_rec,
        "suggested_inspection_area": f"{locality}, {taluka}",
        "ai_source": "deterministic_fallback",
    }


@_safe_observe("06_Recurring_Hotspot_Analysis")
def analyze_records_into_hotspots(
    records: List[Dict[str, Any]],
    data_scope: str = "PRODUCTION",
    enable_ai: bool = True,
    min_reports_to_emit: int = 2,
) -> List[Dict[str, Any]]:
    """
    Core spatio-temporal clustering algorithm.
    1. Groups geographically proximate complaints in the same category group.
    2. Separates same-window duplicate reports of ONE incident from distinct recurring incidents.
    3. Computes evidence strength, uncertainty notes, and Gemini possible root-cause analysis.
    """
    cfg = get_hotspot_config()
    prox_km = cfg["proximity_km"]
    window_days = cfg["same_incident_window_days"]
    min_sim = cfg["min_similarity"]
    min_rec = cfg["min_recurring_incidents"]

    # Sort chronologically for deterministic clustering
    cleaned: List[Dict[str, Any]] = []
    for r in records:
        dt = _parse_dt(r.get("created_at"))
        if not dt:
            continue
        cleaned.append({
            **r,
            "_dt": dt,
            "_resolved_dt": _parse_dt(r.get("resolved_at")),
            "_cat_group": _category_group(r.get("category_id", "")),
            "_loc_norm": _normalize_locality(r.get("locality", "")),
            "_desc": mask_pii(str(r.get("description") or r.get("summary") or "")),
        })
    cleaned.sort(key=lambda x: x["_dt"])

    # Step 1: Partition into geographical + category-group buckets
    buckets: List[List[Dict[str, Any]]] = []
    bucket_reasons: List[set[str]] = []
    for rec in cleaned:
        placed = False
        for idx, b in enumerate(buckets):
            anchor = b[0]
            if anchor["_cat_group"] != rec["_cat_group"]:
                continue
            ok, reason = _locations_match(anchor, rec, prox_km)
            if ok:
                b.append(rec)
                bucket_reasons[idx].add(reason)
                placed = True
                break
        if not placed:
            buckets.append([rec])
            bucket_reasons.append(set())

    results: List[Dict[str, Any]] = []
    for idx, bucket in enumerate(buckets):
        if len(bucket) < min_reports_to_emit:
            continue

        # Step 2: Cluster reports inside bucket into DISTINCT incidents
        incidents: List[Dict[str, Any]] = []
        grouping_reasons = sorted(bucket_reasons[idx])
        low_sim_pairs = 0
        has_missing_gps = any(r.get("latitude") is None or r.get("longitude") is None for r in bucket)
        has_broad_loc = any(_locality_key(r["_loc_norm"]) in ("unspecified", "nanded", "district", "town") for r in bucket)
        any_repair = False

        for rec in bucket:
            merged = False
            for inc in reversed(incidents):
                days_gap = (rec["_dt"] - inc["_last_dt"]).total_seconds() / 86400.0
                # If prior incident was already resolved/repaired BEFORE this report arrived,
                # ALWAYS treat this as a NEW recurring incident!
                prior_resolved = inc["_resolved_dt"]
                if prior_resolved is not None and rec["_dt"] > prior_resolved:
                    continue
                if _is_resolved_status(inc["status"]) and days_gap > window_days:
                    continue
                if days_gap <= window_days:
                    sim = _jaccard_similarity(inc["description"], rec["_desc"])
                    same_spot_same_day = False
                    if (
                        days_gap <= 1.0
                        and inc.get("latitude") is not None and inc.get("longitude") is not None
                        and rec.get("latitude") is not None and rec.get("longitude") is not None
                    ):
                        spot_km = _haversine_km(
                            float(inc["latitude"]), float(inc["longitude"]),
                            float(rec["latitude"]), float(rec["longitude"]),
                        )
                        same_spot_same_day = spot_km <= 0.15
                    if sim >= min_sim or same_spot_same_day:
                        inc["report_ids"].append(rec["grievance_id"])
                        inc["report_count"] += 1
                        inc["_last_dt"] = rec["_dt"]
                        inc["end_date"] = rec["_dt"].isoformat().replace("+00:00", "Z")
                        inc["similarities"].append(sim)
                        if not inc.get("resolved_date") and rec["_resolved_dt"]:
                            inc["_resolved_dt"] = rec["_resolved_dt"]
                            inc["resolved_date"] = rec["_resolved_dt"].isoformat().replace("+00:00", "Z")
                            inc["status"] = rec.get("status", inc["status"])
                        merged = True
                        why = f"similarity={sim:.2f}" if sim >= min_sim else "same-day exact location (<=0.15 km)"
                        grouping_reasons.append(
                            f"Merged {rec['grievance_id']} with {inc['report_ids'][0]} (within {days_gap:.1f}d, {why})"
                        )
                        break
                    else:
                        low_sim_pairs += 1
            if not merged:
                if _is_resolved_status(rec.get("status", "")) or rec["_resolved_dt"] is not None:
                    any_repair = True
                incidents.append({
                    "incident_id": f"INC-{len(incidents) + 1:02d}",
                    "report_ids": [rec["grievance_id"]],
                    "report_count": 1,
                    "start_date": rec["_dt"].isoformat().replace("+00:00", "Z"),
                    "end_date": rec["_dt"].isoformat().replace("+00:00", "Z"),
                    "resolved_date": rec["_resolved_dt"].isoformat().replace("+00:00", "Z") if rec["_resolved_dt"] else None,
                    "resolution_text": mask_pii(str(rec.get("resolution_text") or "")),
                    "description": rec["_desc"],
                    "location": rec["_loc_norm"],
                    "latitude": rec.get("latitude"),
                    "longitude": rec.get("longitude"),
                    "status": rec.get("status", "OPEN"),
                    "similarities": [],
                    "_first_dt": rec["_dt"],
                    "_last_dt": rec["_dt"],
                    "_resolved_dt": rec["_resolved_dt"],
                })

        # Count repair cycles: distinct resolved incident followed by a newer distinct incident
        repair_cycles = 0
        for i in range(len(incidents) - 1):
            cur = incidents[i]
            nxt = incidents[i + 1]
            if cur["_resolved_dt"] is not None or _is_resolved_status(cur["status"]):
                if nxt["_first_dt"] > (cur["_resolved_dt"] or cur["_last_dt"]):
                    repair_cycles += 1

        report_count = len(bucket)
        distinct_count = len(incidents)
        first_dt = incidents[0]["_first_dt"]
        last_dt = incidents[-1]["_last_dt"]
        span_days = max(0, int((last_dt - first_dt).total_seconds() // 86400))

        # Step 3: Classify pattern & evidence strength
        if distinct_count == 1:
            pattern_type = "SINGLE_INCIDENT"
            evidence_strength = "INSUFFICIENT"
            evidence_label = "Single incident (multiple reports)"
            review_priority = "LOW"
            ranking_score = round(10.0 + report_count * 1.5, 1)
        elif distinct_count >= 3 and (repair_cycles >= 1 or span_days >= 60):
            pattern_type = "RECURRING_HOTSPOT"
            evidence_strength = "STRONG"
            evidence_label = "Strong evidence of recurrence"
            review_priority = "HIGH"
            ranking_score = round(50.0 + distinct_count * 12.0 + repair_cycles * 18.0 + min(span_days, 365) * 0.08, 1)
        elif distinct_count >= min_rec:
            pattern_type = "RECURRING_HOTSPOT"
            evidence_strength = "POSSIBLE"
            evidence_label = "Possible recurrence"
            review_priority = "MEDIUM"
            ranking_score = round(30.0 + distinct_count * 10.0 + repair_cycles * 14.0, 1)
        else:
            pattern_type = "INSUFFICIENT_DATA"
            evidence_strength = "INSUFFICIENT"
            evidence_label = "Insufficient evidence"
            review_priority = "LOW"
            ranking_score = round(distinct_count * 5.0, 1)

        # Step 4: Honest uncertainty notes
        uncertainty: List[str] = []
        if has_missing_gps:
            uncertainty.append("GPS coordinates are missing for one or more reports; grouping relied on text locality names.")
        if has_broad_loc:
            uncertainty.append("Location description is broad; nearby complaints may involve separate infrastructure assets.")
        if low_sim_pairs > 0:
            uncertainty.append("Some nearby complaints had dissimilar descriptions and were kept as separate incidents.")
        if repair_cycles > 0 or any_repair:
            uncertainty.append("Previous repair completion records were not independently field-verified unless linked to Extension 04 photo review.")
        if distinct_count < 3 and pattern_type == "RECURRING_HOTSPOT":
            uncertainty.append(f"Only {distinct_count} distinct incidents recorded so far; more history helps confirm recurrence.")
        if pattern_type == "SINGLE_INCIDENT":
            uncertainty.append(f"All {report_count} reports fall within a short window ({window_days} days); treated as 1 ongoing incident, not a recurring failure.")

        # Compute centroid coordinates (or fallback to taluka centroid for map display)
        lats = [float(r["latitude"]) for r in bucket if r.get("latitude") is not None]
        lons = [float(r["longitude"]) for r in bucket if r.get("longitude") is not None]
        if lats and lons:
            center_lat = round(sum(lats) / len(lats), 6)
            center_lon = round(sum(lons) / len(lons), 6)
        else:
            tc = TALUKA_COORDS.get((bucket[0].get("taluka") or "").strip().lower())
            center_lat, center_lon = (tc[0], tc[1]) if tc else (None, None)

        clean_incidents = [
            {k: v for k, v in inc.items() if not k.startswith("_")}
            for inc in incidents
        ]
        case_ids = [r["grievance_id"] for r in bucket]
        taluka = bucket[0].get("taluka") or "Nanded"
        locality = bucket[0]["_loc_norm"]
        cat_id = bucket[0].get("category_id") or "C028"
        cat_name = bucket[0].get("category_name") or bucket[0]["_cat_group"].replace("_", " ").title()

        # Step 5: Gemini AI possible root-cause analysis (only for recurring hotspots or when explicitly enabled)
        ai_payload = {
            "location": f"{locality}, {taluka}",
            "category": f"{cat_id} ({cat_name})",
            "pattern_type": pattern_type,
            "report_count": report_count,
            "distinct_incident_count": distinct_count,
            "repair_cycles": repair_cycles,
            "span_days": span_days,
            "incidents": [
                {
                    "incident_id": i["incident_id"],
                    "grievance_ids": i["report_ids"],
                    "start_date": i["start_date"][:10],
                    "resolved_date": i["resolved_date"][:10] if i["resolved_date"] else None,
                    "status": i["status"],
                    "description": i["description"],
                    "resolution_text": i["resolution_text"],
                }
                for i in clean_incidents
            ],
            "limitations": uncertainty,
        }
        ai_out = _call_gemini_root_cause(ai_payload, enable_ai=enable_ai and pattern_type == "RECURRING_HOTSPOT")
        if ai_out:
            ai_source = f"gemini:{ai_out.get('_model', 'gemini')}"
            explanation = mask_pii(str(ai_out.get("explanation") or "")).strip()
            possible_causes = ai_out.get("possible_causes") or []
            if not isinstance(possible_causes, list):
                possible_causes = []
            possible_causes = [
                {
                    "cause": mask_pii(str(c.get("cause") if isinstance(c, dict) else c)),
                    "reasoning": mask_pii(str(c.get("reasoning", "") if isinstance(c, dict) else "")),
                }
                for c in possible_causes
                if str(c).strip()
            ]
            recommendation = mask_pii(str(ai_out.get("recommendation") or "")).strip()
            insp_area = mask_pii(str(ai_out.get("suggested_inspection_area") or f"{locality}, {taluka}")).strip()
        else:
            det = _build_deterministic_analysis(
                cat_group=bucket[0]["_cat_group"],
                pattern_type=pattern_type,
                locality=locality,
                taluka=taluka,
                report_count=report_count,
                distinct_incidents=distinct_count,
                repair_cycles=repair_cycles,
                case_ids=case_ids,
                span_days=span_days,
            )
            ai_source = det["ai_source"]
            explanation = det["explanation"]
            possible_causes = det["possible_causes"]
            recommendation = det["recommendation"]
            insp_area = det["suggested_inspection_area"]

        import hashlib
        geo_suffix = ""
        if lats and lons and center_lat is not None and center_lon is not None:
            geo_key = f"{round(center_lat, 2)}:{round(center_lon, 2)}"
            geo_suffix = "-" + hashlib.sha1(geo_key.encode("utf-8")).hexdigest()[:6].upper()
        hotspot_id = f"HOT-{_safe_slug(data_scope, 8)}-{_safe_slug(cat_id, 6)}-{_safe_slug(taluka, 6)}-{_safe_slug(locality, 14)}{geo_suffix}"
        results.append({
            "hotspot_id": hotspot_id,
            "data_scope": data_scope,
            "taluka": taluka,
            "locality": locality,
            "category_id": cat_id,
            "category_name": cat_name,
            "center_lat": center_lat,
            "center_lon": center_lon,
            "pattern_type": pattern_type,
            "report_count": report_count,
            "distinct_incident_count": distinct_count,
            "repair_cycles": repair_cycles,
            "first_incident_date": first_dt.isoformat().replace("+00:00", "Z"),
            "last_incident_date": last_dt.isoformat().replace("+00:00", "Z"),
            "span_days": span_days,
            "evidence_strength": evidence_strength,
            "evidence_strength_label": evidence_label,
            "ranking_score": ranking_score,
            "incidents_json": clean_incidents,
            "case_ids_json": case_ids,
            "grouping_reasons_json": sorted(set(grouping_reasons)),
            "uncertainty_notes_json": uncertainty,
            "ai_source": ai_source,
            "ai_possible_causes_json": possible_causes,
            "ai_explanation": explanation,
            "ai_disclaimer": AI_DISCLAIMER,
            "recommendation_text": recommendation,
            "suggested_inspection_area": insp_area,
            "review_priority": review_priority,
        })

    results.sort(key=lambda x: (-x["ranking_score"], -x["distinct_incident_count"]))
    return results


def persist_hotspots(db: Session, items: List[Dict[str, Any]], data_scope: str) -> List[HotspotCluster]:
    """Upsert hotspots for a data_scope while preserving existing officer review decisions."""
    now = utcnow()
    saved: List[HotspotCluster] = []
    seen_ids: set[str] = set()

    for data in items:
        hid = data["hotspot_id"]
        seen_ids.add(hid)
        existing = db.query(HotspotCluster).filter(HotspotCluster.hotspot_id == hid).first()
        if existing:
            preserve_rec = existing.inspection_status in ("MODIFIED", "APPROVED", "ASSIGNED", "COMPLETED", "REJECTED")
            for k, v in data.items():
                if preserve_rec and k == "recommendation_text":
                    continue
                setattr(existing, k, v)
            existing.updated_at = now
            saved.append(existing)
        else:
            row = HotspotCluster(
                **data,
                inspection_status="PENDING_REVIEW",
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            saved.append(row)

    # Remove stale auto-generated hotspots in this scope that no longer apply and weren't reviewed
    if data_scope in ("DEMO_A", "DEMO_B"):
        stale = (
            db.query(HotspotCluster)
            .filter(HotspotCluster.data_scope == data_scope, ~HotspotCluster.hotspot_id.in_(seen_ids) if seen_ids else True)
            .all()
        )
        for st in stale:
            db.delete(st)

    db.commit()
    for row in saved:
        db.refresh(row)
    return saved


def run_production_hotspot_analysis(db: Session, enable_ai: bool = True) -> List[HotspotCluster]:
    """Analyse real DB `grievances` (never mixing synthetic DEMO_A/DEMO_B records)."""
    cats = {c.category_id: c.category_name for c in db.query(CategoryMaster).all()}
    tickets = db.query(GrievanceTicket).order_by(GrievanceTicket.created_at.asc()).all()
    records = [
        {
            "grievance_id": t.grievance_id,
            "category_id": t.category_id or "C028",
            "category_name": cats.get(t.category_id or "", t.department or "General"),
            "taluka": t.taluka or "Nanded",
            "locality": t.locality or "Unspecified",
            "description": t.masked_text or t.ai_summary or "",
            "summary": t.ai_summary or "",
            "created_at": t.created_at,
            "resolved_at": t.resolved_at,
            "resolution_text": t.resolution_notes or "",
            "status": t.status or "OPEN",
            "latitude": t.latitude,
            "longitude": t.longitude,
        }
        for t in tickets
    ]
    items = analyze_records_into_hotspots(records, data_scope="PRODUCTION", enable_ai=enable_ai)
    return persist_hotspots(db, items, data_scope="PRODUCTION")


def get_demo_records(scope: str) -> List[Dict[str, Any]]:
    """Clearly labelled synthetic demo records (NEVER inserted into production `grievances`)."""
    if scope == "DEMO_A":
        return [
            {
                "grievance_id": "GRV-DEMO-001",
                "category_id": "C003",
                "category_name": "Water Supply",
                "taluka": "Nanded",
                "locality": "Sample Nagar, Ward 12",
                "description": "Major water pipeline leakage outside Sample Nagar Water Tank, Ward 12.",
                "created_at": "2026-01-10T09:00:00Z",
                "resolved_at": None,
                "resolution_text": "",
                "status": "OPEN",
                "latitude": 19.1421,
                "longitude": 77.3242,
            },
            {
                "grievance_id": "GRV-DEMO-002",
                "category_id": "C003",
                "category_name": "Water Supply",
                "taluka": "Nanded",
                "locality": "Sample Nagar, Ward 12",
                "description": "Same water pipeline leakage outside Sample Nagar Water Tank flooding the road.",
                "created_at": "2026-01-11T10:30:00Z",
                "resolved_at": None,
                "resolution_text": "",
                "status": "OPEN",
                "latitude": 19.1425,
                "longitude": 77.3245,
            },
            {
                "grievance_id": "GRV-DEMO-003",
                "category_id": "C003",
                "category_name": "Water Supply",
                "taluka": "Nanded",
                "locality": "Sample Nagar, Ward 12",
                "description": "Water pipeline leakage still flowing heavily at Sample Nagar Water Tank, Ward 12.",
                "created_at": "2026-01-12T08:15:00Z",
                "resolved_at": None,
                "resolution_text": "",
                "status": "IN_PROGRESS",
                "latitude": 19.1422,
                "longitude": 77.3241,
            },
        ]
    if scope == "DEMO_B":
        return [
            {
                "grievance_id": "GRV-DEMO-101",
                "category_id": "C003",
                "category_name": "Water Supply",
                "taluka": "Nanded",
                "locality": "Sample Nagar, Ward 12",
                "description": "Water leakage reported near Sample Nagar main pipeline valve, Ward 12.",
                "created_at": "2026-01-10T09:00:00Z",
                "resolved_at": "2026-01-14T16:00:00Z",
                "resolution_text": "Pipeline joint patched and pressure checked by field team.",
                "status": "RESOLVED",
                "latitude": 19.1421,
                "longitude": 77.3242,
            },
            {
                "grievance_id": "GRV-DEMO-102",
                "category_id": "C003",
                "category_name": "Water Supply",
                "taluka": "Nanded",
                "locality": "Sample Nagar, Ward 12",
                "description": "New water leakage reported again at Sample Nagar main pipeline valve, Ward 12.",
                "created_at": "2026-04-15T11:00:00Z",
                "resolved_at": "2026-04-19T17:30:00Z",
                "resolution_text": "Cracked underground pipe section replaced and backfilled.",
                "status": "RESOLVED",
                "latitude": 19.1423,
                "longitude": 77.3244,
            },
            {
                "grievance_id": "GRV-DEMO-103",
                "category_id": "C003",
                "category_name": "Water Supply",
                "taluka": "Nanded",
                "locality": "Sample Nagar, Ward 12",
                "description": "Another water leakage and road seepage near Sample Nagar main pipeline valve, Ward 12.",
                "created_at": "2026-08-20T09:45:00Z",
                "resolved_at": None,
                "resolution_text": "",
                "status": "OPEN",
                "latitude": 19.1422,
                "longitude": 77.3243,
            },
        ]
    return []


def run_demo_hotspots(db: Session, scope: str = "BOTH", enable_ai: bool = True) -> List[HotspotCluster]:
    scopes = ["DEMO_A", "DEMO_B"] if scope == "BOTH" else [scope]
    saved_all: List[HotspotCluster] = []
    for sc in scopes:
        records = get_demo_records(sc)
        items = analyze_records_into_hotspots(records, data_scope=sc, enable_ai=enable_ai)
        saved_all.extend(persist_hotspots(db, items, data_scope=sc))
    return saved_all
