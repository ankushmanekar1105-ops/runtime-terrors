# Global Supervisor Live Hackathon Demo Guide

All 3 demos below were executed and verified end-to-end in real Google Chrome via `backend/tests/run_ui_global_supervisor.py` (**5/5 PASS in 90.03s**, report: `reports/Supervisor-UI-Test-Report.html`).

## Demo 1 — Automatic Assignment (No Supervisor Intervention)
1. **Citizen** submits: `"Water is leaking from a broken pipeline near my house."`
2. Backend identifies `C003` / Water Supply (`D002`), checks active department & eligible Duty Officers, and auto-assigns directly to the least-loaded Water Duty Officer.
3. **Log in as Water Duty Officer** → complaint appears immediately in **My Queue** (`gs_03_demo1_auto_assigned_water_officer.png`).
4. **Log in as Global Supervisor** → **Pending Manual Assignment** does **NOT** include this clean complaint (`All Complaints` still shows it for global oversight).

## Demo 2 — Unclear Complaint & Manual Assignment
1. **Citizen** submits: `"There is a serious infrastructure problem near the main market and I am unsure which department handles it."` (unclassified / low confidence `< 0.60`).
2. **Log in as Global Supervisor** (notice Department dropdown is **hidden** on login — global role!).
3. Open **Global Supervisor Dashboard → Pending Manual Assignment** (`gs_04_demo2_supervisor_global_dashboard.png`).
4. Highlight AI suggested department, honest confidence score (`35%`), review reason (`UNCLASSIFIED; Low AI classification confidence`), SLA deadline & remaining hours.
5. Select **Target Department** (`D001 — Public Works Department`) → observe **Duty Officer** dropdown dynamically filters to **only** `D001` officers with active workload.
6. Enter remarks & click **Assign** → complaint leaves Pending queue and appears immediately on the Road Duty Officer dashboard.
7. Click **Department Workload** tab (`gs_06_supervisor_department_workload.png`) to show live officer availability and active counts.

## Demo 3 — Department Conflict & Reassignment History
1. **Log in as Road Duty Officer (`D001`)** → open the assigned complaint (`gs_07_demo3_duty_report_incorrect.png`).
2. Fill **Report Incorrect Assignment / Request Reassignment** reason and submit.
3. **Log in as Global Supervisor** → open **Incorrect Assignments** tab (`gs_08_demo3_supervisor_incorrect_tab.png`).
4. Reassign to **`D002 — Water Supply Department`** → select Water Duty Officer → enter conflict-resolution remarks → click **Assign**.
5. Open **Assignment History** tab (`gs_09_demo3_assignment_history.png`) showing all 5 immutable events (`AUTO_ASSIGNED`, `ROUTED_TO_SUPERVISOR`, `MANUAL_ASSIGNED`, `INCORRECT_ASSIGNMENT_REPORTED`, `REASSIGNED`) with PII scrubbed (`[EMAIL_REDACTED]`).

## Bonus Admin Demo — Single Active Supervisor & Safe Replacement
1. **Log in as Policy Admin** → scroll to **Global Supervisor & Staff User Management** (`gs_01_admin_create_supervisor_hidden_dept.png`).
2. Select **Global Supervisor** → show department field hidden & cleared automatically.
3. Try creating a second Global Supervisor → blocked cleanly (`409` message in UI, `gs_02_duplicate_supervisor_blocked.png`).
4. Use **Replace Active Global Supervisor** (`gs_10_admin_safe_supervisor_replacement.png`) to swap leadership with zero lost complaints or history.
