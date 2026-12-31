# E3 Multi-Department Parallel & Sequential Task — Root Cause Report

## 1. Original Bug Reproduction
Exact complaint tested in an isolated SQLite database (`hf_e3_repro.db`, offline fallback mode):

> *"A burst water main in CIDCO, Nanded flooded the road surface and shorted the adjacent streetlight pole. Water supply needs repair, the street light needs inspection, and the road needs resurfacing once dry."*

### Observed "Before Fix" Behavior (`task-1843`)
| Layer | Observed Defect |
|---|---|
| **AI / Classifier Draft** | Classified as `C009` (`Electricity Distribution Department`, `confidence=0.72`) instead of `C003` (`Water Supply Department`) because `"water main"` / `"burst water main"` were absent from `C003` keywords. |
| **AI Prompt (`agents.py`)** | `_try_gemini_intake()` JSON schema only requested `category_id` and `secondary_category_id` — no `is_multi_department`, `tasks[]`, `depends_on[]`, or `readiness_condition`. |
| **Dependency Graph (`task_service.py`)** | `GRV-2026-0001-T3` (`D001`, Road) depended **only** on `['GRV-2026-0001-T1']` (Water) — omitting `T2` (Electricity) and any physical readiness condition (`"Road is dry and safe"`). |
| **Premature Assignment** | `BLOCKED` task `T3` was immediately assigned `assigned_officer_id = 10` (`Road Officer`) before prerequisites completed. |
| **Officer Queue Visibility (`main.py`)** | `GET /api/officer/tickets` returned `water: []`, `elec: []`, `road: []`, `sup: ['GRV-2026-0001']` — **zero** Duty Officers saw the complaint in their dashboard! |
| **Task List Scoping (`main.py`)** | `GET /api/officer/tasks?scope=PRODUCTION` leaked ALL 3 departments' tasks to every Duty Officer. |
| **Evidence Cross-Dept Scope (`main.py`)** | `upload_case_image`, `list_grievance_evidence`, `submit_ticket_evidence`, and `update_officer_ticket` called `_ticket_in_staff_scope(user, ticket)` without `db=db`, denying Electricity/Road officers (`404`). |
| **Frontend Button Bug (`tasks.js`)** | Real Chrome E2E caught that `POST /api/auth/login` does not return `user_id`/`id`, causing `myUid = null` so `"Complete My Task"` was hidden from Duty Officers until fixed by decoding JWT `sub`. |
| **Parent Conflict Counter (`routing_service.py`)** | `unassignable_tasks` counted intentionally unassigned `BLOCKED` tasks as `NO_AVAILABLE_OFFICER`. |

## 2. AI Output: Before vs After
- **Before:** Single `category_id: "C009"`, `secondary_category_id: "C004"`, no `depends_on` for `T2`, no `readiness_condition`.
- **After:** `category_id: "C003"` (`Water Supply Department`), `is_multi_department: true`, 3 structured tasks:
  - `T1` (`D002` Water Supply): `status: READY`, `depends_on: []`, assigned immediately.
  - `T2` (`D005` Electricity): `status: READY`, `depends_on: []`, assigned immediately.
  - `T3` (`D001` Public Works / Road): `status: BLOCKED`, `depends_on: ["T1", "T2"]`, `readiness_condition: "Road is dry and safe"`, `assigned_officer_id: null`.

## 3. Langfuse Trace Validation
- `01_Conversational_Intake_Agent` is wrapped with `@_safe_observe("01_Conversational_Intake_Agent", capture_input=False, capture_output=False)` and recursive `_scrub()` PII redaction.
- In isolated local tests, `GEMINI_API_KEY` was intentionally unset (deterministic offline rule fallback) and the OTLP exporter returned `401 Unauthorized` (no live Langfuse ingestion in test env — zero secrets exposed).
- **Finding:** The root cause was **not** Langfuse; it spanned AI schema omission, `C003` keyword gap, `task_service.py` single-parent dependency wiring, missing notifications, `main.py` officer ticket/task scoping, missing `db=db` on evidence routes, and `tasks.js` `myUid` JWT decoding.

## 4. Files Modified
- [database.py](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/backend/app/database.py)
- [schemas.py](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/backend/app/schemas.py)
- [agents.py](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/backend/app/agents.py)
- [routing_service.py](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/backend/app/routing_service.py)
- [task_service.py](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/backend/app/task_service.py)
- [main.py](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/backend/app/main.py)
- [config.js](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/frontend/js/config.js)
- [api.js](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/frontend/js/api.js)
- [tasks.js](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/frontend/js/tasks.js)
- [app.js](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/frontend/js/app.js)
- [officers.js](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/frontend/js/officers.js)
- [index.html](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/frontend/index.html) & [sw.js](file:///c:/Users/ankus/OneDrive/programing/runtime%20terrors/frontend/sw.js) (`?v=20261231m` / `sukrut-shell-v34`)
