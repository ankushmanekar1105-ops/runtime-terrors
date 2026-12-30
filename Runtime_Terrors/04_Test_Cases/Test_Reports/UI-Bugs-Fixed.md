# UI Bugs Discovered & Fixed (Real Chrome Playwright Testing)

Every issue caught while running the actual Sukrut frontend (`http://127.0.0.1:5500`) against the live FastAPI backend (`http://127.0.0.1:8000`) in Google Chrome:

| # | Area | Severity | Bug Discovered | Root Cause | Fix Applied | Retest |
|---|------|----------|----------------|-----------|-------------|--------|
| 1 | **E1 Frontend** | High | Policy Admin had no UI form for live single-rule runtime updates (`POST /api/admin/policy-versions/live-patch` existed on backend only). | Only the 4-CSV V2–V4 upload panel had been wired in `policyAdminView()`. | Added **Live Policy & Schema Update (Instant — No Restart)** form in `frontend/js/app.js`, wired `policyLivePatch` in `config.js`/`api.js`, bumped cache to `?v=20261231d` / `sukrut-shell-v25`. | **PASS** (`UI-E1`) |
| 2 | **SQLite / Backend Concurrency** | Critical | Policy Admin page froze forever (`Loading active policy…`, `Loading senior officers…`, `Local backend took too long to respond`) when 3 parallel GETs fired on load. | SQLite lacked `WAL` journal mode and `busy_timeout=30000` (and runner used an undrained `subprocess.PIPE` that deadlocked uvicorn logging on Windows). | Added `timeout=30` + `PRAGMA journal_mode=WAL` + `PRAGMA busy_timeout=30000` in `backend/app/database.py`, and redirected uvicorn logs to `reports/logs/ui_backend.log`. | **PASS** (`UI-E1`–`UI-EDGE`) |
| 3 | **E1 Backend** | High | Live policy patches applied on `V1` were ignored on new submissions (already caught & fixed during API matrix testing; re-verified in Chrome). | `submit_grievance()` checked `if active_vnum >= 2:` only. | Added `_has_active_live_patches(db)` check in `submit_grievance()`. | **PASS** (`UI-E1`) |
| 4 | **E4 Frontend + Backend** | High | Duty Officer modal previously lacked attempt counter, lock state, `difference_score`, and blocked reassignment dropdown disabling. | Implemented across `evidence.js`, `officers.js`, `app.js`, `routing_service.py`, `main.py`, `database.py`, `schemas.py`. | Re-verified in real Chrome (`e4_01_suspicious_attempt_1_of_5.png`: `SUSPICIOUS`, `Diff: 0.0%`, `Attempt 1 / 5 — 4 remaining`). | **PASS** (`UI-E4`) |

## Verified Behavior (Confirmed Not Bugs)
- **Conflict routing on offline fallback (`UI-E4`):** When `GEMINI_API_KEY` was unset, `GRV-2026-0004` (`offline_fallback` draft) routed straight to `D002` **Supervisor's Conflict Queue** (`e4_00_supervisor_conflict_queue.png`) instead of dumping onto the Duty Officer. Assigning it via the real Supervisor UI dropdown moved it cleanly to `Duty Water UI`.
- **Automatic reconnect retry (`UI-E5`):** Re-enabling browser connectivity immediately triggered the native `online` event listener and synced `GRV-2026-0005` cleanly with **exactly 1** DB record.
