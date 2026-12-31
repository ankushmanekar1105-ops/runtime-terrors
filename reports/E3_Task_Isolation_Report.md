# E3 Task Isolation Report

## Summary
Verifies strict task-level ownership, independent completion, independent verification, evidence isolation, reopening cascade, and closure gating so completing one department's task **never** resolves sibling tasks or the parent grievance.

## Verified Isolation Guarantees
1. **Cross-department & wrong-officer protection (`E3-M15`, `E3-M16`):**
   - Water officer attempting `POST /api/officer/tasks/{elec_task_id}/complete` -> **`403 Forbidden`**.
   - Unassigned second Water officer attempting to complete Water's task -> **`403 Forbidden`**.
2. **Independent completion (`E3-M05`, `E3-M06`, `E3-M08`, `E3-M09`, `E3-M10`):**
   - `POST /api/officer/tasks/{task_id}/complete` updates **only** that `task_id` (`COMPLETED` + `PENDING_VERIFICATION`).
   - Water-first: Water=`COMPLETED/VERIFIED`, Elec=`READY`, Road=`BLOCKED`, progress=`33%`, parent=`IN_PROGRESS`.
   - Electricity-first: Elec=`COMPLETED/VERIFIED`, Water=`READY`, Road=`BLOCKED`, progress=`33%`, parent=`IN_PROGRESS`.
3. **Premature parent closure blocked (`E3-M32`):**
   - `PATCH /api/officer/tickets/{gid}` with `status="RESOLVED"` or `"CLOSED"` returns **`409 Conflict`** while any mandatory task is incomplete, unverified, or flagged `needs_review`.
   - Frontend `#update` modal disables `RESOLVED`/`CLOSED` options on multi-department grievances while tasks remain.
4. **Duplicate completion blocked (`E3-M13`):**
   - Submitting completion twice returns **`409 Conflict`**.
5. **Evidence isolation (`E3-M31`):**
   - `Attachment.task_id` and `EvidenceSubmission.task_id` scope uploads per task; cross-department officers gain scoped access via `_ticket_in_staff_scope(user, ticket, db=db)`.
6. **Supervisor individual reassignment (`E3-M18`):**
   - `POST /api/officer/tasks/{task_id}/assign` reassigns only the target task, logs `AssignmentHistory` (`TASK_REASSIGNED`), notifies the new officer, and preserves sibling tasks.
7. **Prerequisite reopening cascade (`E3-M20`):**
   - `POST /api/officer/tasks/{task_id}/reopen` reverts the task, re-blocks unstarted `READY` dependents, flags already-started/completed dependents with `needs_review=True` **without erasing prior evidence or history**, and moves the parent ticket back to `IN_PROGRESS`.

## Regression Suite Result
**24/24 Backend `pytest` Tests PASSED (100.0%)**
- `test_e3_multi_dept_m01_m40.py`: 2/2 PASS
- `test_ext03_tasks.py`: 4/4 PASS
- `test_global_supervisor_sup_t01_t50.py`: 3/3 PASS
- `test_api_contract.py`: 8/8 PASS
- `test_e1_to_e5_comprehensive.py`: 4/4 PASS
- `test_ext07_reopen_escalation.py`: 3/3 PASS
