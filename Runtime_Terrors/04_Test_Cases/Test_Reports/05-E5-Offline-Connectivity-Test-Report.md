# 05 — E5: Silent Citizens and Poor Connectivity Test Report

## Summary
- **Functionality Tested:** Draft save/resume/delete (authenticated & guest), cross-user draft isolation, `Idempotency-Key` duplicate prevention (sequential & 4-way concurrent retries), payload-conflict rejection (`409`), configurable reminder intervals, simulated-clock duplicate reminder prevention, urgent vs general silence escalation, citizen reply after reminder, and strict non-punitive rule (**silence NEVER closes or resolves a case**).
- **Test Suites:** `backend/tests/test_ext05_connectivity.py` (5 tests) + `INT-T08`/`INT-T09`/`INT-T10` in `test_e1_to_e5_comprehensive.py`.

## Real Bug Discovered & Fixed
- **Duplicate simulated-clock reminder bug (`backend/app/connectivity_service.py`):** `send_single_reminder()` recorded `utcnow()` (real wall clock) instead of `effective_now` (simulated clock). Re-running `run_reminder_and_escalation_sweep(simulate_hours_forward=30)` immediately sent a duplicate Reminder #2! Fixed by adding `sent_at: Optional[datetime] = None` to `send_single_reminder()` and passing `sent_at=effective_now`.

## Coverage Summary

| Test Area | Result | Evidence |
|-----------|--------|----------|
| Draft save, resume, delete & cross-user isolation (E5-T01–T03, T25) | **PASS** | `test_demo_d_draft_save_resume_delete_and_rbac`, `INT-T08` |
| Idempotent retry & single DB row / reference (E5-T05–T14) | **PASS** | `test_demo_a_and_b_idempotent_retry_prevents_duplicate_grievances`, `INT-T10` (4 concurrent threads → 1 row) |
| Payload conflict on reused key | **PASS** | `test_idempotency_payload_conflict_and_role_scoped_detail_access` |
| Duplicate reminder prevention on repeat sweep (E5-T20) | **PASS** | Fixed `sent_at=effective_now` + verified in `INT-T09` |
| Urgent vs silent citizen escalation (E5-T18, T21) | **PASS** | `test_demo_c_silent_citizen_reminders_and_non_punitive_escalation`, `test_urgent_case_escalation_separate_from_silence` |
| Silence never auto-closes (E5-T22) | **PASS** | Status remains non-terminal in all sweep tests |
| Browser IndexedDB/offline UI screenshots (E5-T03/T04/T16/T17) | **BLOCKED (tooling)** | Playwright not installed; `offline.js` syntax-checked (`node --check`) |
