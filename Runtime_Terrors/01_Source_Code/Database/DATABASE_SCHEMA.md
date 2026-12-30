# Database Schema & Migrations

- **Canonical ORM:** `01_Source_Code/Backend/app/database.py` (SQLAlchemy 2.0 declarative models).
- **Alembic Linear Chain (`0001` → `0008`):**
  1. `0001_hf_extensions` — isolated `hf` schema tables
  2. `0002_accounts_and_media` — staff lifecycle & private attachments
  3. `0003_immutable_policy_snapshots` — DB immutability triggers
  4. `0004_policy_admin_snapshots` — policy snapshots, rejection & impact logs
  5. `0005_widen_mfa_secret` — Fernet-encrypted TOTP secrets
  6. `0006_hf_unified_consolidation` — origin tracking columns
  7. `0007_complaint_translation` — Marathi/Hindi→English translation columns
  8. `0008_global_supervisor_routing` — `assignment_history`, `department_directory.is_active`, AI routing columns, and partial unique index `uq_single_active_global_supervisor`
- **Single Active Global Supervisor Constraint:**
  ```sql
  CREATE UNIQUE INDEX IF NOT EXISTS uq_single_active_global_supervisor
  ON users (role) WHERE role = 'SUPERVISOR' AND is_active = TRUE;
  ```
- **Seed Data (`seeds/`):** `department_directory.csv`, `grievance_category_master.csv`, `mock_grievance_history.csv`, `users_auth.csv`.
