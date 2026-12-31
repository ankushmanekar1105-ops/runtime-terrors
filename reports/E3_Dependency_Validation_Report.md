# E3 Dependency Validation Report (E3-M01 .. E3-M40 Matrix)

## DAG Engine & Deterministic Validator
- `validate_ai_task_plan(db, raw_tasks)` validates:
  - Existing department IDs (`DepartmentDirectory` + canonical aliases)
  - Unique local `task_id` keys
  - Valid `depends_on` references (rejects missing refs)
  - Self-dependency rejection
  - 3-color DFS circular dependency detection
- `unlock_dependent_tasks()` enforces **strict AND logic** across all prerequisites + mandatory `readiness_condition` confirmation (`confirm_task_readiness()`) using atomic compare-and-swap updates.

## E3-M01 .. E3-M40 Status Matrix
| ID | Scenario | Result | Evidence |
|---|---|---|---|
| E3-M01 | Single-department complaint | **PASS** | `test_e3_all_remaining_edge_cases` |
| E3-M02 | Two independent parallel departments | **PASS** | `test_e3_all_remaining_edge_cases` |
| E3-M03 | Three independent parallel departments | **PASS** | `test_e3_all_remaining_edge_cases` |
| E3-M04 | Two parallel → one dependent (AND) | **PASS** | `test_cidco_water_first_and_elec_first_and_readiness` + Chrome E2E |
| E3-M05 | Water completes first | **PASS** | Pytest + Chrome E2E (`33%` → `67%` → `100%`) |
| E3-M06 | Electricity completes first | **PASS** | Pytest Run B |
| E3-M07 | Simultaneous completion/verification | **PASS** | `ThreadPoolExecutor(2)` unlock count == 1 |
| E3-M08 | Water does not resolve Electricity | **PASS** | Pytest + Chrome E2E |
| E3-M09 | Electricity does not resolve Water | **PASS** | Pytest Run B |
| E3-M10 | One task cannot resolve parent | **PASS** | `409` on premature parent resolve |
| E3-M11 | Road blocked until both prereqs done | **PASS** | `409` + Chrome E2E |
| E3-M12 | Road auto-assigned after unlock | **PASS** | `assigned_officer_id == road_u.id` + Chrome E2E |
| E3-M13 | Duplicate completion request rejected | **PASS** | `409 Conflict` |
| E3-M14 | Duplicate dependent assignment prevented | **PASS** | Atomic CAS + `assignment_notified_at` guard |
| E3-M15 | Unauthorized officer completion rejected | **PASS** | `403 Forbidden` |
| E3-M16 | Cross-department officer completion rejected | **PASS** | `403 Forbidden` |
| E3-M17 | Missing officer in 1 dept → Supervisor only | **PASS** | Water assigned; Elec `pending_assignment=True` |
| E3-M18 | Supervisor reassigns single task | **PASS** | `POST /api/officer/tasks/{id}/assign` |
| E3-M19 | Evidence/verification rejected for 1 dept | **PASS** | Water stays `VERIFIED`; dependent stays `BLOCKED` |
| E3-M20 | Completed prerequisite reopened | **PASS** | `CX-T3` re-blocked, `CX-T2` `needs_review=True` |
| E3-M21 | Invalid AI dependency graph rejected | **PASS** | Bad dept & missing ref rejected |
| E3-M22 | Circular & self-dependency prevention | **PASS** | DFS cycle guard (`400` / rejected) |
| E3-M23 | Mixed parallel & sequential workflow | **PASS** | `CX-T1..CX-T5` 5-task DAG |
| E3-M24 | One prerequisite unlocks multiple tasks | **PASS** | `CX-T1` unlocked `{"CX-T2", "CX-T3"}` |
| E3-M25 | Multiple tasks same department | **PASS** | `CX-T1` & `CX-T2` both `D002` |
| E3-M26 | Persistence across restart/session | **PASS** | `test_ext03_tasks.py` |
| E3-M27 | Network failure safety | **PASS** | Pre-existing E5 suite (`test_ext05_connectivity.py`) |
| E3-M28 | Offline/idempotent retry no duplicate tasks | **PASS** | `duplicate_prevented=True` |
| E3-M29 | Individual task SLA tracking & overdue | **PASS** | `overdue` & `remaining_time_label` per task |
| E3-M30 | Parent grievance history preserved | **PASS** | Same `grievance_id` + full `department_tasks` |
| E3-M31 | Individual task evidence isolation | **PASS** | `Attachment.task_id` & `EvidenceSubmission.task_id` |
| E3-M32 | Premature parent closure rejected | **PASS** | `409 Conflict` |
| E3-M33 | Simultaneous reassign & verify | **PASS** | Atomic DB update + row refresh |
| E3-M34 | Dashboard progress after refresh | **PASS** | Chrome E2E `p_cit.reload()` → `100%` |
| E3-M35 | Langfuse trace schema | **PARTIAL** | `@_safe_observe` verified; live Langfuse export returned `401` in offline test env |
| E3-M36 | Unrelated grievances unchanged | **PASS** | Single-dept ticket intact |
| E3-M37 | Single-department workflow preserved | **PASS** | `total_mandatory_tasks == 0` |
| E3-M38 | Road stays blocked if readiness pending | **PASS** | `READINESS_PENDING` until confirmed + Chrome E2E |
| E3-M39 | 4+ departments complex DAG | **PASS** | `D002`, `D005`, `D003`, `D001` (`CX-T1..T5`) |
| E3-M40 | Complete lifecycle via real frontend | **PASS** | `E3_MULTI_DEPT_BROWSER_E2E_PASS` |

## Remaining Limitations
- Live Gemini online task-plan extraction and live Langfuse ingestion were **not** exercised with production API keys in the isolated test environment (deterministic offline fallback verified end-to-end).
- Neon `production` has **not** been modified locally; new columns on `department_tasks` auto-create via idempotent `_ensure_task_columns()` on deploy.
