# 01 — E1: Live Policy and Schema Changes Test Report

## Summary
- **Functionality Tested:** Sequential V2→V3→V4 CSV policy activation, invalid snapshot rejection, **new live runtime policy/schema patching (`POST /api/admin/policy-versions/live-patch`)**, dynamic department reassignment, SLA reduction/extension from original submission time, past-due SLA breach risk flagging, mandatory field addition without re-asking supplied answers, taluka-scoped isolation, duplicate/out-of-order/concurrent safety, DB rollback, RBAC, and audit logging.
- **Why Tested:** Policy and schema rules must take effect while the app is running without restart or code changes, while preserving every open grievance's ID, timestamp, evidence, and history.
- **How It Works:** `PolicySnapshot` stores immutable versioned JSON snapshots (`V1`–`V4`) with SHA-256 digests. `activate_policy_snapshot()` handles strict sequential V2–V4 CSV upgrades; `apply_live_policy_patch()` applies atomic single-rule or batch overrides on the active snapshot and re-evaluates only open cases (`OPEN`, `IN_PROGRESS`, `HUMAN_REVIEW`).

## Key Bugs Found & Fixed
1. **Live patches on `V1` ignored on new submissions:** `submit_grievance()` only applied evaluated `dept`/`due` when `active_vnum >= 2`. Fixed by checking `active_vnum >= 2 or has_local_override or _has_active_live_patches(db)`.
2. **Past-due recalculated deadlines not flagged:** When SLA reduction moved `sla_deadline < now`, `sla_breach_risk` remained `False`. Fixed in both `activate_policy_snapshot()` and `apply_live_policy_patch()`.
3. **Missing explicit rollback guards:** Wrapped commits in `try/except IntegrityError` (`409`/idempotent `noop`) and `except Exception` (`500` clean rollback, active policy untouched).

## Mandatory Test Cases

| Test ID | Feature | Expected | Actual | Status | Evidence |
|---------|---------|----------|--------|--------|----------|
| E1-T01 | V2 → V3 → V4 conversion | Sequential atomic upgrades | V1→V2→V3→V4 passed; invalid V3 rejected | **PASS** | `test_policy_lifecycle.py` + `test_e1_to_e5_comprehensive.py` |
| E1-T02 | Live department reassignment | Open Nanded C001 moves `D001` → `D003` | Migrated atomically, `affected_count=2` | **PASS** | `test_e1_live_policy_and_schema_changes_full_matrix` |
| E1-T03 | Live SLA reduction | 5d → 4d from original `created_at` | `(sla_deadline - orig_ts).days == 4` | **PASS** | DB assertion |
| E1-T04 | Live SLA extension | 4d → 12d from original `created_at` | `(sla_deadline - orig_ts).days == 12` | **PASS** | DB assertion |
| E1-T05 | Add mandatory field | `nearest_landmark` added to C001 | `missing_fields_json == ["nearest_landmark"]` | **PASS** | DB + API assertion |
| E1-T06 | Retain original grievance ID | Same `GRV-E1-NANDED` | Preserved identically | **PASS** | DB assertion |
| E1-T07 | Retain history & evidence | Prior `AuditLog` + `EvidenceSubmission` kept | Count grew (`1 -> 2` + `PolicyImpactLog=1`) | **PASS** | DB assertion |
| E1-T08 | Deadline from original timestamp | `orig_ts + new_days`, NOT `now + new_days` | Verified exact delta (`4d`, `12d`) | **PASS** | DB assertion |
| E1-T09 | Don't re-ask supplied fields | `GRV-E1-NANDED-2` had `nearest_landmark` | `missing_fields_json == []` | **PASS** | DB assertion |
| E1-T10 | New grievance uses updated policy | Gets `D003` + `nearest_landmark` immediately | Returned `department_id == "D003"` & `missing_fields` | **PASS** | Fixed V1 patch bug & verified |
| E1-T11 | Invalid JSON/type rejected | `422` | Bad range `10..1`, bad SLA `0`, bad dept `D999` → `422` | **PASS** | API assertions |
| E1-T12 | Missing required config rejected | `422` | Empty live-patch body → `422` | **PASS** | API assertion |
| E1-T13 | Previous policy active after failure | Active snapshot unchanged | Verified `V2` active after `invalid_V3/*` | **PASS** | `test_policy_lifecycle.py` |
| E1-T14 | Duplicate patch/update idempotent | `noop: true`, `affected_count: 0` | Exact replay returned `noop=True` | **PASS** | API + DB assertions |
| E1-T15 | Out-of-order version rejected | `409` on V1 → V3 | Returned `409` | **PASS** | API assertion |
| E1-T16 | Concurrent policy updates | Zero `500`, one activates, one noop/`409` | ThreadPool(2) returned `{200, 200/409}` | **PASS** | Concurrency test |
| E1-T17 | Multiple open grievances migrated | Both Nanded open tickets migrated | `affected_count == 2` | **PASS** | DB assertion |
| E1-T18 | Location-specific isolation | Ardhapur C001 untouched | Still `D001`, `5d` SLA | **PASS** | DB assertion |
| E1-T19 | Past-due recalculated deadline | Flagged `sla_breach_risk=True` | `tn.sla_breach_risk is True` | **PASS** | DB assertion |
| E1-T20 | Unauthorized modification blocked | `403` for Citizen | Returned `403` | **PASS** | API assertion |
| E1-T21 | DB failure rollback | Clean `500`, prior `12d` SLA intact | Mocked `PolicyImpactLog` failure rolled back | **PASS** | DB assertion |
| E1-T22 | Persistence after session reopen | Active snapshot persists in DB | Fresh `SessionLocal()` confirmed `V3`/`V4` | **PASS** | DB assertion |
| E1-T23 | Completed grievance untouched | `GRV-E1-CLOSED` remains `RESOLVED`/`D001` | Unchanged | **PASS** | DB assertion |
| E1-T24 | Simultaneous submit + policy update | Zero `500`, valid status codes | ThreadPool(2) passed (`200/201` + `200/409`) | **PASS** | Concurrency test |
| E1-T25 | Audit log verification | `POLICY_REEVALUATED`, `PolicyImpactLog`, `AccountAuditEvent` | All 3 tables populated | **PASS** | DB assertions |

## Individual Grievance Rescheduling & Overrides (E1-G01–E1-G28)

- **Functionality Added:** Extended the **Live Policy & Schema Update (Instant — No Restart)** form to support **3 strictly separated update scopes**: `GRIEVANCE` (single complaint by Grievance ID), `CATEGORY_TALUKA`, and `CATEGORY`.
- **Endpoints:**
  - `GET /api/admin/grievances/{grievance_id}/summary` — fetches current ticket metadata, department, assigned officer, original filing timestamp, SLA days, deadline, remaining time, and override history.
  - `POST /api/admin/policy-versions/live-patch/preview` — returns exact scope, affected complaint count, and before/after diff prior to applying.
  - `POST /api/admin/policy-versions/live-patch` — atomically applies individual or bulk updates with mandatory `reason`, mutually exclusive `sla_days` vs `new_deadline`, optimistic concurrency (`expected_rev`), idempotent `idempotency_key`, closed-ticket guard (`409`), and no silent fallback from an invalid Grievance ID to bulk.
- **Database Columns & Audit Table:** Added `individual_override_active`, `override_deadline`, `override_sla_days`, `override_field_specs_json` on `grievance_tickets`, plus append-only `grievance_override_history` (with unique nullable `idempotency_key`). Bulk/snapshot activations respect `individual_override_active`.
- **Real Bugs Caught & Fixed During Verification:**
  1. Missing `pick_least_loaded_duty_officer` import in `backend/app/main.py` caused `500 NameError` during individual department reassignment.
  2. `POLICY_ADMIN` lacked read-only metadata access to `GET /api/grievances/{grievance_id}` (returning `403` when inspecting `override_history`); granted read-only access inside `get_grievance_detail()` only without widening `_ticket_in_staff_scope()` (keeping private attachment bytes restricted).
  3. Removed a misplaced `override_history` reference to undefined `override_hist_rows` inside `dispute_grievance()`.
  4. Restored `_effective_role(user.role) in _STAFF_ROLES` inside `submit_missing_policy_answers()`.

### Verification Results

| Suite | Result | Key Evidence |
|-------|--------|--------------|
| `backend/tests/test_e1_individual_grievance_override.py` (`E1-G01`–`E1-G28` + Critical Isolation) | **PASS** (1/1 bundle) | `GRV-101`→7d, `GRV-102`→5d, `GRV-103`→5d, new `GRV-104`→5d; dept reassignment, individual-only dynamic field, closed `409`, stale `expected_rev` `409`, double-click idempotency, bulk protection |
| `backend/tests/test_policy_lifecycle.py` (regression) | **PASS** (3/3) | Combined run: **4 passed in 38.79s** |
| Real Chrome Playwright (`backend/tests/run_ui_e1_individual_override.py`) | **PASS** (`E1_INDIVIDUAL_UI_DEMO_PASS`) | `GRV-2026-0001=7d, GRV-2026-0002=5d, GRV-2026-0003=5d, GRV-2026-0004=5d` |

### Real Chrome UI Screenshots
- [e1g_01_before_reschedule.png](UI-Screenshots/e1g_01_before_reschedule.png) — Grievance fetched with `INDIVIDUAL GRIEVANCE` scope banner (`5 days` SLA).
- [e1g_02_confirmation_preview.png](UI-Screenshots/e1g_02_confirmation_preview.png) — Locked `Category ID`/`Taluka` + confirmation preview modal (`5 Days → 7 Days`, `Affected Complaints: 1`).
- [e1g_03_after_reschedule.png](UI-Screenshots/e1g_03_after_reschedule.png) — Updated to `OPEN · OVERRIDDEN`, `7 days` SLA, `168h left`.

## Remaining Limitations
- Individual override columns and `grievance_override_history` auto-create via idempotent startup `_ensure_grievance_columns()` / `Base.metadata.create_all()`; Neon `production` has **not** been modified locally and will receive them on next deploy.
