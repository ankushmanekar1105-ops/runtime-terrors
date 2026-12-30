# Global Supervisor Migration Report

**Migration Revision:** `0008_global_supervisor_routing` (chains cleanly from `0007_complaint_translation`).  
**Backward Compatibility:** Safe on both SQLite and PostgreSQL (Neon). Zero user deletions, zero complaint deletions, zero history deletions.

## Schema Changes (Additive Only)
1. **`grievances` columns:**
   - `ai_suggested_department` (`VARCHAR(255)`, nullable)
   - `ai_suggested_department_id` (`VARCHAR(32)`, nullable)
   - `ai_confidence` (`FLOAT`, nullable — strictly `NULL` when model provides no meaningful score)
   - `supervisor_queue_category` (`VARCHAR(48)`, nullable, indexed)
   - `routing_source` (`VARCHAR(48)`, nullable)
   - `pending_assignment` (`BOOLEAN NOT NULL DEFAULT FALSE`, indexed)
2. **`department_directory.is_active`** (`BOOLEAN NOT NULL DEFAULT TRUE`)
3. **`assignment_history` table** (append-only audit log)
4. **Partial Unique Index `uq_single_active_global_supervisor`:**
   - Created on `users (role) WHERE role = 'SUPERVISOR' AND is_active = TRUE` (`is_active = 1` on SQLite).
   - **Safe Pre-Check:** `ensure_global_supervisor_unique_index()` checks if `COUNT(*) > 1` active supervisors exist on legacy databases before creating the index. If duplicates exist, startup logs a warning and skips index creation until Admin runs the safe consolidation workflow.

## Safe Migration Workflow for Legacy Department-Specific Supervisors
1. Admin opens **Policy Version Management → Global Supervisor & Staff User Management**.
2. `GET /api/admin/global-supervisor` detects `needs_migration: true` if >1 active supervisors exist or if the active supervisor has a legacy `department_id`.
3. Admin chooses which existing supervisor account to retain and clicks **Consolidate to 1 Global Supervisor** (`POST /api/admin/global-supervisor/migrate`).
4. Backend atomically:
   - Deactivates extra legacy supervisors (`is_active = False`, bumps `session_version`) — **never deletes rows**.
   - Clears `department_id = None` on the retained Global Supervisor.
   - Reassigns all open supervisor-owned complaints to the retained Global Supervisor with `SUPERVISOR_REPLACED` entries in `assignment_history`.
   - Creates `uq_single_active_global_supervisor` to permanently enforce single-active uniqueness.

## Neon `production` Note
- **Neon `production` data was NOT modified during any automated or Playwright test.**
- When ready to deploy to Render/Neon `production`, run `alembic upgrade head` (or let startup idempotent helpers run) and inspect `GET /api/admin/global-supervisor` if multiple active supervisors currently exist on `production`.
