# Live Demo Guide — Sukrut (Team Runtime Terrors)

Reproduce every showcased workflow using the real screenshots in `03_Demo/Screenshots/`:

1. **Global Supervisor Creation & Duplicate Prevention (`01_Admin_Global_Supervisor_Create.png`, `15_Duplicate_Global_Supervisor_Blocked.png`)**
   - Log in as `POLICY_ADMIN` → open **Global Supervisor & Staff User Management**.
   - Select **Global Supervisor** → department selector hides & clears automatically.
   - Attempt creating a second active Global Supervisor → blocked with `409 Conflict`.
2. **Demo 1 — AI Automatic Assignment (`04_AI_Automatic_Assignment.png`)**
   - Citizen submits: `"Water is leaking from a broken pipeline near my house."`
   - Directly auto-assigned to Water Duty Officer (`D002`); bypasses Global Supervisor Pending queue.
3. **Demo 2 — Unclear Complaint & Manual Assignment (`06_Global_Supervisor_Dashboard.png`, `07_Manual_Assignment.png`, `18_Department_Workload.png`)**
   - Citizen submits: `"There is a serious infrastructure problem near the main market and I am unsure which department handles it."`
   - Global Supervisor selects `D001` Public Works → Duty Officer dropdown filters exclusively to `D001` → assigns with remarks.
4. **Demo 3 — Department Conflict & Immutable History (`08_Department_Conflict.png`, `20_Grievance_Assignment_Timeline.png`)**
   - Road Duty Officer clicks **Report Incorrect Assignment** with reason.
   - Global Supervisor opens **Incorrect Assignments**, reassigns to `D002` Water Supply, and views full 5-event **Assignment History**.
5. **E1 Live Policy & Schema Change (`09_Live_Policy_Update.png`, `10_Schema_Missing_Field_Prompt.png`)**
   - Admin applies live patch (`D003`, `4d`, `nearest_landmark`) with zero restart; Citizen sees only the missing field prompt on the same `GRV-` ID.
6. **E2 Adversarial Input Defense (`11_Adversarial_Input_Handling.png`, `21_Admin_Security_Audit_Events.png`)**
   - Complaint with injected admin/close instructions stays open; `SecurityEvent` logged and scrubbed.
7. **E3 Multi-Department Dependencies & Hand-off Loops (`12_Department_Dependencies.png`, `13_Handoff_Loop_Detection.png`)**
   - Burst pipe + road + lamp decomposes into 3 linked tasks; unchanged `D005 → D001 → D005` loop triggers red lock & Senior Officer escalation.
8. **E4 Image Verification (`14_Image_Verification.png`)**
   - Identical before/after upload flags `SUSPICIOUS` (`Diff: 0.0%`), `Attempt 1 / 5 — 4 remaining`, and locks/escalates at attempt 5.
9. **E5 Offline Submission & Auto-Retry (`16_Offline_Submission.png`, `17_Automatic_Retry.png`)**
   - Disconnect network → queued in IndexedDB with `Idempotency-Key`; reconnect → auto-syncs **exactly 1** grievance.
10. **Safe Supervisor Replacement (`19_Safe_Supervisor_Replacement.png`) & Mobile UI (`23_Mobile_Responsive_390x844.png`)**
