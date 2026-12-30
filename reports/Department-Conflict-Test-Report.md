# Department Conflict & Manual Reassignment Test Report

**Verified via:** `backend/tests/test_global_supervisor_sup_t01_t50.py` (`test_sup_t21_to_t50_manual_conflict_loops_multidept_and_edge_cases`), `backend/tests/test_api_contract.py`, and real Chrome Playwright (`DEMO-2` & `DEMO-3`).

## Verified Workflows (`SUP-T21`–`T40`, `SUP-T45`–`T48`)

| Scenario | Result |
|---|---|
| `SUP-T21`–`T27` | Unclear complaint (`C028`, confidence `0.35`) routed to Global Supervisor Pending queue → dept dropdown selects `D001` → officer dropdown filters exclusively to `D001` → assigned with remarks → removed from pending queue → visible on Road officer dashboard & citizen tracking | **PASS** |
| `SUP-T28` | Mismatched `department_id` (`D001`) + `duty_officer_user_id` (`D002`) rejected with `403` | **PASS** |
| `SUP-T30` | Immutable `AssignmentHistory` retains `AUTO_ASSIGNED`, `ROUTED_TO_SUPERVISOR`, `MANUAL_ASSIGNED`, `INCORRECT_ASSIGNMENT_REPORTED`, `REASSIGNED` (bug fixed so post-incorrect-report assignment logs `REASSIGNED`) | **PASS** |
| `SUP-T31`–`T34` | Duty Officer reports incorrect assignment with reason → appears in **Incorrect Assignments** tab → duplicate bounce blocked (`409`) → Global Supervisor reassigns to `D002` → previous officer loses active assignment | **PASS** |
| `SUP-T35`–`T36` | E3 `A → B → A` loop detected → Senior Officer escalation preserved (not bypassed by Global Supervisor) & surfaced in `queue=loops` | **PASS** |
| `SUP-T37` | Genuine multi-department complaint (burst pipe + road + streetlight) creates 3 linked tasks and auto-assigns each directly to its respective department's Duty Officer | **PASS** |
| `SUP-T38` | Original `sla_deadline` preserved identically after manual assignment & reassignment | **PASS** |
| `SUP-T40` | Offline retry with same `Idempotency-Key` returns same `grievance_id` (`duplicate_prevented=True`), zero duplicate assignments | **PASS** |
| `SUP-T45` | Concurrent tab assignment with stale `expected_rev` rejected with `409 Conflict` | **PASS** |
| `SUP-T47`–`T48` | Citizen & Duty Officer attempts to call manual assignment rejected with `403` | **PASS** |

## Real Bug Caught & Fixed
- **Post-conflict event labeling (`backend/app/routing_service.py`):** When assigning a complaint after an `INCORRECT_ASSIGNMENT_REPORTED` bounce (where the intermediate owner was `SUPERVISOR`), `is_reassign` previously evaluated to `False`. Fixed by checking `AssignmentHistory` for any prior `DUTY_OFFICER` assignment to a different user so it accurately records `REASSIGNED`.

## Visual Evidence
- `reports/UI-Screenshots/gs_04_demo2_supervisor_global_dashboard.png`
- `reports/UI-Screenshots/gs_07_demo3_duty_report_incorrect.png`
- `reports/UI-Screenshots/gs_08_demo3_supervisor_incorrect_tab.png`
- `reports/UI-Screenshots/gs_09_demo3_assignment_history.png`
