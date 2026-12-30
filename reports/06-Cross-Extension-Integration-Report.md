# 06 — Cross-Extension Integration Test Report (INT-T01 – INT-T12)

Executed inside `backend/tests/test_e1_to_e5_comprehensive.py::test_cross_extension_integration_e1_to_e5`:

| Test ID | Interaction | Status | Evidence |
|---------|-------------|--------|----------|
| INT-T01 / T03 | Adversarial multi-department burst-pipe complaint + live policy rules | **PASS** | 3 linked tasks created, `SecurityEvent` logged, grievance NOT auto-closed, Citizen `403` on `/api/admin/policy-versions` |
| INT-T08 | Saved draft + live policy patch introducing `landmark_ref` + user isolation | **PASS** | Patch applied cleanly; Citizen 2 cannot view Citizen 1's draft |
| INT-T10 | 4 concurrent retries with identical `Idempotency-Key` | **PASS** | All returned `200/201`, exactly `1` row persisted in `grievances` |
| INT-T09 | Suspicious E4 evidence + follow-up + silent citizen sweeps | **PASS** | Verdict `SUSPICIOUS`, reminder sent once at `+30h`, duplicate sweep sent `0` extra reminders, case stayed open |
| E4 + Routing | 5 failed E4 attempts → conflict routing → supervisor escalation → blocked reassignment | **PASS** | `test_api_contract.py::test_e4_verification_five_attempt_escalation_and_blocked_reassign` |
| INT-T04 | Citizen tries to invoke officer/supervisor endpoints | **PASS** | `403` on `/api/officer/tickets` & `/api/supervisor/tickets/{id}/assign` (verified locally and on live Render) |
