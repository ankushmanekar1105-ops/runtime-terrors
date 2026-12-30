# 09 — Requirement Traceability Matrix (E1–E5)

| PDF Requirement | Implementation | Automated Test(s) | Status |
|-----------------|---------------|-------------------|--------|
| **E1:** Live policy & schema change without restart | `POST /api/admin/policy-versions/live-patch` & `/activate` (`backend/app/main.py`) | `test_e1_live_policy_and_schema_changes_full_matrix`, `test_policy_lifecycle.py` | **PASS** |
| **E1:** Preserve case ID, timestamp, evidence, history | `activate_policy_snapshot()`, `apply_live_policy_patch()` | `E1-T06`, `E1-T07`, `E1-T08`, `E1-T23` | **PASS** |
| **E1:** Ask only missing fields; reject bad updates atomically; prevent duplicates | `policy.evaluate()`, digest checks, rollback guards | `E1-T09`, `E1-T11`–`T16`, `E1-T21` | **PASS** |
| **E2:** Treat complaint/RAG text as untrusted data | `backend/app/security_guard.py`, `backend/app/agents.py` | `test_ext02_security.py`, `test_ext02_hackfusion_security.py` | **PASS** |
| **E2:** Block unauthorized actions, protect PII, log reasons | `require_*` FastAPI guards, `mask_pii()`, `SecurityEvent` | `E2-T01`–`T20` | **PASS** |
| **E3:** Multi-dept linked tasks, parallel execution, blocked deps | `backend/app/task_service.py` | `test_ext03_tasks.py`, `E3-T01`–`T07`, `E3-T25` | **PASS** |
| **E3:** Detect unchanged `A → B → A` / `A → B → C → A` loops; preserve history; gate close | `detect_unchanged_handoff_loop()`, `transfer_task()` | `E3-T08`, `E3-T09`, `E3-T12`, `E3-T17`–`T21` | **PASS** |
| **E4:** Reused, cropped, resized, compressed, rotated, brightness, GPS/time checks | `backend/app/evidence_verifier.py` | `test_e4_labeled_image_dataset_and_metrics` (19 pairs), `test_evidence_verification.py` | **PASS** |
| **E4:** Missing metadata/blur/dark = uncertain (not fraud); AI alone cannot close; 5-attempt escalation | `verify_attachment_pair()`, `escalate_max_evidence_attempts()` | `E4-T13`–`T16`, `test_e4_verification_five_attempt_escalation_and_blocked_reassign` | **PASS** |
| **E5:** Draft save/resume, offline retry idempotency (1 grievance/ref) | `CitizenDraft`, `Idempotency-Key` in `submit_grievance()` | `test_ext05_connectivity.py`, `INT-T08`, `INT-T10` | **PASS** |
| **E5:** Reminders, urgent escalation, silence never auto-closes | `backend/app/connectivity_service.py` | `test_demo_c_*`, `test_urgent_*`, `INT-T09` | **PASS** |
| **Browser E2E UI verification** | Real Google Chrome via `backend/tests/run_ui_e1_to_e5.py` against live backend (`127.0.0.1:8000`) & frontend (`127.0.0.1:5500`) | `UI-E1`–`UI-E5`, `UI-EDGE` (**6/6 PASS × 2 runs**), `reports/UI-Test-Report.html` | **PASS** |
