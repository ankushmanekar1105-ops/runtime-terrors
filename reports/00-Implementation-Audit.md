# 00 — Implementation Audit (E1–E5)

**Date:** 2026-12-31  
**Scope:** Extensions E1 through E5 (E6 and E7 preserved outside current change/test scope).  
**Specification Source:** `data/docs/Extensions 1.pdf` (HackFusion 4.0 Participant Brief, 3 pages).

## Architecture Overview
- **Backend:** FastAPI (`backend/app/main.py`), SQLAlchemy ORM (`backend/app/database.py`), Alembic linear migrations (`0001_hf_extensions` → `0007_complaint_translation`) + idempotent startup column upgrades (`_ensure_grievance_columns()`, `_ensure_draft_columns()`, `_ensure_user_columns()`).
- **Frontend:** Vanilla JS SPA (`frontend/index.html`, `frontend/js/{config,api,offline,categories,roles,i18n,app,officers,evidence,hotspots,tasks,chatbot}.js`) + Service Worker (`frontend/sw.js`, `sukrut-shell-v19`).
- **Services:**
  - **E1:** `backend/app/extensions/policy.py`, Policy Admin routes in `backend/app/main.py` (`/api/admin/policy-versions/*`).
  - **E2:** `backend/app/security_guard.py`, `backend/app/agents.py` (untrusted boundary wrapping, PII scrubbing, append-only `SecurityEvent`).
  - **E3:** `backend/app/task_service.py` (multi-dept DAG, DFS cycle prevention, verification lifecycle, unchanged A→B→A / A→B→C→A loop detection, Senior Officer escalation).
  - **E4:** `backend/app/evidence_verifier.py`, `backend/app/media_service.py`, `backend/app/storage.py`, `backend/app/routing_service.py` (5-attempt cap + supervisor escalation + blocked reassignment).
  - **E5:** `backend/app/connectivity_service.py`, `frontend/js/offline.js`, `Idempotency-Key` enforcement in `submit_grievance()`.

## Audit Matrix (Baseline → Final)

| Extension | Area | Baseline Status | Gap / Bug Found | Resolution | Final Status |
|-----------|------|----------------|-----------------|------------|--------------|
| **E1** | V2 → V3 → V4 CSV conversion & rejection | DONE | No explicit `IntegrityError`/rollback guard; past-due deadline after SLA reduction wasn't flagged `sla_breach_risk=True` | Added explicit `try/except IntegrityError/Exception` rollback + past-due `sla_breach_risk` flagging | **DONE** |
| **E1** | Live single-rule policy & schema changes (no restart / no full 4-CSV) | PARTIAL | Only full 4-CSV V2–V4 uploads existed; `submit_grievance()` ignored patches applied while `V1` was active | Added `POST /api/admin/policy-versions/live-patch` (`LivePolicyPatchRequest`), digest idempotency, location isolation, atomic rollback, and fixed `submit_grievance()` to apply live patches even on `V1` | **DONE** |
| **E2** | Prompt injection, PII masking, RBAC, RAG poisoning defense | DONE | No regressions across 15 baseline tests | Verified via full regression suite (`test_ext02_security.py`, `test_ext02_hackfusion_security.py`) | **DONE** |
| **E3** | Multi-dept decomposition, parallel tasks, DAG cycle guard, verification & loop detection | DONE | Verified both A→B→A and A→B→C→A unchanged loops vs legitimate progress returns | Full E3 test coverage added & passed (`test_ext03_tasks.py` + `test_e1_to_e5_comprehensive.py`) | **DONE** |
| **E4** | Deterministic anti-spoofing (hash/pHash/dHash/crop/EXIF/GPS/blur) | PARTIAL | Missing rotation (`90°/180°/270°`), dark-image detection, pixel/structural `difference_score`; falsy `0 or 99` bug broke exact 0-bit rotation matches; `NEAR_DUPLICATE_BEFORE_AFTER` false-positived genuine repairs; brightness-adjusted copies slipped past `dHash` | Added `compute_visual_difference()` (`difference_score`, `structural_corr`, `structural_nmae`), `rotated_dhashes`, `compute_brightness_score()`, fixed `0 or 99` bug, added center 66%/75% crop hashes, and added lighting-invariant duplicate check | **DONE** |
| **E4** | 5-attempt cap, auto-escalation & blocked reassignment | DONE (previous pass) | Earlier `422` short-circuited identical SHA-256 uploads before attempt counting | Removed early `422` so identical uploads record `SUSPICIOUS` + increment attempts + block/escalate on attempt 5 | **DONE** |
| **E5** | Offline drafts, idempotent retry, reminders, urgent escalation, silence ≠ resolution | PARTIAL | `send_single_reminder()` wrote `utcnow()` instead of `effective_now`, letting duplicate simulated-clock sweeps fire immediately | Fixed `send_single_reminder(..., sent_at=effective_now)` and verified concurrent retry deduplication | **DONE** |
| **Browser UI** | Automated Playwright UI tests, traces, videos & screenshots | PARTIAL | Policy Admin lacked single-rule live-patch UI; SQLite lacked WAL/busy_timeout causing parallel-GET hang; `evidence.js`/`officers.js` needed attempt/lock/disabled-dropdown UI | Wired `#pa-live-patch`, enabled SQLite WAL + 30s timeout, verified E4 UI, ran 6/6 real Chrome Playwright tests × 2 consecutive runs (`reports/UI-Test-Report.html`) | **DONE** |

## Environment Constraints
- **Isolated Test DB:** All pytest and Playwright UI runs use temporary SQLite databases under `%TEMP%` or `backend/tests/_test_ext*.db`; Neon `production` data is never modified during tests.
- **Browser Automation:** `playwright` + `ffmpeg` installed in `backend/venv`, running installed Google Chrome (`channel="chrome"`). `cv2` is not installed (`PIL`, `numpy`, `imagehash`, `pytest`, `httpx`, `alembic` are installed).
- **Offline Deterministic Verification:** E4 labeled image benchmark runs with `EVIDENCE_ENABLE_AI=false` so metrics measure real deterministic computer-vision checks (not mocked AI answers).
- **Pre-existing Out-of-Scope Note:** `backend/tests/test_accounts_and_media.py:337` still asserts the older `422` exact-duplicate behavior alongside its pre-existing line 348 failure.
