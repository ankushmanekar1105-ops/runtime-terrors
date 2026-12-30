# Global Supervisor Architecture

**Date:** 2026-12-31  
**Status:** Implemented & verified (backend + database constraint + frontend UI + Chrome Playwright demos)

## Core Architecture Shift
- **Previous:** Department-specific `SUPERVISOR` accounts (`roles.js` set `requires_department: true`; `main.py` rejected inviting a supervisor without `department_id`/`taluka`; `pick_department_supervisor()` matched only a single department; multiple active supervisors were permitted).
- **Now:** **Single Active Global Supervisor** across all departments (`department_id = None`, `requires_department: false`), paired with department-specific `DUTY_OFFICER` accounts (mandatory valid active `department_id`) and existing `SENIOR_OFFICER` / `POLICY_ADMIN` governance.

## Key Guarantees
1. **DB-Level Uniqueness (`uq_single_active_global_supervisor`):**
   - Partial unique index on `users (role) WHERE role = 'SUPERVISOR' AND is_active = TRUE` (SQLite: `is_active = 1`).
   - Enforced across concurrent creation requests (`SUP-T04`: 4-thread race produced exactly `1 × 201` and `3 × 409`).
2. **Role Separation:**
   - `POLICY_ADMIN`: creates/replaces/migrates the Global Supervisor, manages Duty Officers & policies, toggles department active status.
   - `SUPERVISOR` (**Global**): sees complaints across ALL departments; default queue surfaces only pending/conflicted/escalated cases; assigns/reassigns to any valid active department's Duty Officer; **cannot** bypass mandatory E3 Senior Officer loop escalation.
   - `DUTY_OFFICER`: department mandatory; receives auto-assigned clean complaints directly; can submit **"Report Incorrect Assignment"** with reason.
   - `SENIOR_OFFICER`: retains district-wide escalation & E3 loop override authority.
3. **Durable Fallback When No Global Supervisor Exists (`SUP-T41`):**
   - Complaints remain preserved with `pending_assignment = True` and `routing_source = 'PENDING_ADMIN_NO_SUPERVISOR'`; active `POLICY_ADMIN` and `SENIOR_OFFICER` accounts receive in-app notifications.
4. **Immutable Assignment History (`assignment_history` table):**
   - Records `AUTO_ASSIGNED`, `ROUTED_TO_SUPERVISOR`, `PENDING_NO_SUPERVISOR`, `MANUAL_ASSIGNED`, `REASSIGNED`, `INCORRECT_ASSIGNMENT_REPORTED`, `SUPERVISOR_REPLACED`, and `E4_MAX_ATTEMPTS_ESCALATED`.
   - Never deletes prior rows; preserves original `grievance_id`, `created_at`, `sla_deadline`, and evidence.

## Files Updated
- **Database & Migration:** `backend/app/database.py`, `backend/alembic/versions/0008_global_supervisor_routing.py`
- **Routing & Tasks:** `backend/app/routing_service.py`, `backend/app/task_service.py`
- **API & Schemas:** `backend/app/schemas.py`, `backend/app/main.py`
- **Frontend:** `frontend/js/roles.js`, `frontend/js/config.js`, `frontend/js/api.js`, `frontend/js/officers.js`, `frontend/js/app.js`, `frontend/index.html`, `frontend/sw.js` (`?v=20261231e` / `sukrut-shell-v26`)
