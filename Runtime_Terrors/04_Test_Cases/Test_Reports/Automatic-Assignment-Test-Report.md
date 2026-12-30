# Automatic Assignment & Routing Test Report

**Test Module:** `backend/tests/test_global_supervisor_sup_t01_t50.py` + `backend/tests/test_api_contract.py`  
**Environment:** Isolated temporary SQLite database (`%TEMP%\hf_gs_test.db`), `GEMINI_API_KEY=""` (deterministic verification).

## Verified Scenarios (`SUP-T01`–`SUP-T20`, `SUP-T41`–`SUP-T44`)

| Scenario | Expected Behavior | Verified Result | Status |
|---|---|---|---|
| `SUP-T01`–`T02` | Create Global Supervisor without department (clears stale `department_id`) | `department_id: None`, UI hides & disables dept input | **PASS** |
| `SUP-T03` | Prevent duplicate active Global Supervisor | `409 Conflict` with replacement guidance | **PASS** |
| `SUP-T04` | Concurrent duplicate supervisor creation (4 threads) | Exactly `1 × 201`, `3 × 409` via DB partial unique index | **PASS** |
| `SUP-T05` | Global Supervisor accesses all departments | `queue=all` returns Water, Road, Electricity, Sanitation | **PASS** |
| `SUP-T06`–`T07` | Duty Officer requires valid department | Missing dept → `422`; valid `D002` → `201` | **PASS** |
| `SUP-T08` / `T42` | Safe Global Supervisor replacement | Old deactivated, pending complaints transferred, `SUPERVISOR_REPLACED` logged | **PASS** |
| `SUP-T09`–`T12` | Clean Water/Road/Electricity/Sanitation complaints auto-assigned | Directly assigned to respective dept Duty Officers | **PASS** |
| `SUP-T13` | Clean complaints bypass supervisor default pending queue | Absent from default queue, visible in `queue=all` | **PASS** |
| `SUP-T14`–`T15` | Multiple Duty Officers load-balanced; inactive excluded | Two Water officers split evenly (`1`/`1`); inactive skipped | **PASS** |
| `SUP-T16` | No available Duty Officer (`D011`) | Routed with `NO_AVAILABLE_OFFICER` to Global Supervisor | **PASS** |
| `SUP-T17` | AI failure / timeout (`ai_error=True`) | `AI_FAILURE`, `ai_confidence: None` (never invented) | **PASS** |
| `SUP-T18` | Low AI confidence (`0.32 < 0.60`) | `LOW_CONFIDENCE` routed to Global Supervisor | **PASS** |
| `SUP-T19` | Invalid AI department (`D999`) | `INVALID_DEPARTMENT` routed (bug fixed: no longer treated as policy override) | **PASS** |
| `SUP-T20` | Active policy overrides conflicting AI suggestion (`C001 → D003`) | Assigned to `D003` officer with `routing_source="POLICY_OVERRIDE"` | **PASS** |
| `SUP-T41` | No active Global Supervisor exists | Durable pending queue (`PENDING_ADMIN_NO_SUPERVISOR`) + Admin notified | **PASS** |
| `SUP-T43`–`T44` | Inactive officer or inactive department | Submission routed `INACTIVE_DEPARTMENT`; manual assign rejected `400` | **PASS** |

## Real Bugs Caught & Fixed During Testing
1. **`INVALID_DEPARTMENT` vs `POLICY_OVERRIDE` (`backend/app/main.py`):** `submit_grievance()` previously treated any non-matching `ai_suggested_department_id` (including non-existent `D999`) as a policy override. Fixed by verifying `ai_dept_exists` via `get_department_info()` first.
2. **Duplicate `AssignmentHistory` class definitions (`backend/app/database.py`):** Removed 4 unintended duplicate insertions during initial edit; verified exactly 1 definition remains.
