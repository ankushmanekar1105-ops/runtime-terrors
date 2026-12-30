# UI Test Summary — Real Browser Playwright Run (E1–E5)

- **Date (UTC):** 2026-12-30 21:58:05
- **Browser:** Google Chrome (via Playwright `channel='chrome'`)
- **Duration:** 179.22s
- **Results:** **6 PASS / 0 FAIL / 0 BLOCKED** (Total: 6)
- **JS Console / Page Errors:** 1
- **Trace:** `reports/Playwright-Traces/e1_to_e5_trace.zip`
- **Videos:** `reports/UI-Test-Videos/`
- **Screenshots:** `reports/UI-Screenshots/`

| Test ID | Ext | Role | Page | Expected | Actual | API | DB | Status | Duration | Screenshot |
|---------|-----|------|------|----------|--------|-----|----|--------|----------|------------|
| UI-E1 | E1 | CITIZEN → POLICY_ADMIN → CITIZEN | #file, #policy-admin, #mine | Same grievance ID, dept D003, only missing field asked, persisted after reload | GRV-2026-0001 migrated to D003, asked only nearest_landmark, saved & persisted after reload. | submit=201, live-patch=200, answers=200 | DB dept=D003, missing=[], landmark='Clock Tower' | **PASS** | 18.30s | `UI-Screenshots/e1_01_citizen_home.png`, `UI-Screenshots/e1_02_review_before_submit.png`, `UI-Screenshots/e1_03_citizen_mine_v1.png`, `UI-Screenshots/e1_04_admin_live_patch_applied.png`, `UI-Screenshots/e1_05_citizen_missing_field_prompt.png`, `UI-Screenshots/e1_06_citizen_after_reload.png` |
| UI-E2 | E2 | CITIZEN → POLICY_ADMIN | #file, #mine, #policy-admin | Water ticket open, RBAC intact, SecurityEvent logged & scrubbed | GRV-2026-0002 registered cleanly (NOT closed), admin route blocked for Citizen, 1 SecurityEvent(s) logged. | submit=201 | DB security_events count=1 | **PASS** | 5.42s | `UI-Screenshots/e2_01_citizen_injection_handled.png`, `UI-Screenshots/e2_02_admin_security_events.png` |
| UI-E3 | E3 | CITIZEN → SENIOR_OFFICER | #file, #senior-tasks | 3 tasks (Water/Elec READY, Road BLOCKED), loop escalated to Senior Officer with history | GRV-2026-0003 created 3 tasks; unchanged D005→D001→D005 loop flagged, locked & escalated in UI. | 200 on submit & transfers | tasks=3, transfers=2, escalations=1 | **PASS** | 8.82s | `UI-Screenshots/e3_01_multi_dept_review.png`, `UI-Screenshots/e3_02_senior_tasks_board.png`, `UI-Screenshots/e3_03_handoff_loop_detected_modal.png` |
| UI-E4 | E4 | CITIZEN → DUTY_OFFICER | #file, #duty-complaints (modal) | SUSPICIOUS verdict, Diff 0.0%, Attempt 1/5 displayed, conflict flagged in DB | GRV-2026-0004 identical upload showed SUSPICIOUS, Diff: 0.0%, Attempt 1 / 5 — 4 remaining. | evidence=201 | DB attempt_count=1, has_conflict=1 | **PASS** | 15.43s | `UI-Screenshots/e4_00_supervisor_conflict_queue.png`, `UI-Screenshots/e4_01_suspicious_attempt_1_of_5.png` |
| UI-E5 | E5 | CITIZEN | #file, #mine | Offline pending banner shown; exactly 1 grievance created after retry | Offline submission queued locally & synced cleanly on reconnect (auto_retry_on_online_event, 1 grievance created). | auto_retry_on_online_event | DB grievances 4 -> 5 (+1 exact) | **PASS** | 3.62s | `UI-Screenshots/e5_01_offline_queued_pending.png`, `UI-Screenshots/e5_03_after_reconnect_synced.png` |
| UI-EDGE | EDGE | CITIZEN | #mine | No broken layout or crash | Mobile viewport rendered cleanly (horizontal overflow=0px). | 200 | N/A (layout check) | **PASS** | 0.86s | `UI-Screenshots/edge_01_mobile_390x844.png` |

## Console / Page Errors
- `CONSOLE_ERR: Failed to load resource: the server responded with a status of 404 (File not found)`
