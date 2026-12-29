# Runtime Terrors · Python database and API extension

Copy the backend and docs additions into a **staging checkout**. Merge dependency versions with the host lockfile. There are no replacements for backend/app/main.py, security.py, agents.py, the frontend or run.py. Python modules carry the database migration, contract and worker logic. The migration embeds PostgreSQL-specific DDL. SQLAlchemy owns the connection pool, schema reflection, V1 import and provisioning. FastAPI transaction code uses psycopg 3 from that same synchronous engine.

## Integration order

1. Identify the real Engine exported by database.py, Alembic head, user ID type and verified HTTPBearer dependency. Check the host's Python and package versions against backend/requirements-extensions.txt. Reference tests used Python 3.12, SQLAlchemy 2.0.59 and PostgreSQL 16. Keep DATABASE_URL on the host and retain TLS verification on remote connections. No separate HF_DSN, copied secrets or alternate JWT implementation is needed.
2. With a migration identity, provision restricted NOLOGIN roles hf_api, hf_scanner and hf_worker. Assign them separately to host runtime, isolated evidence scanner and mock dispatcher logins. Do not use the owner at runtime. Take a recoverable snapshot. Generate an Alembic revision descending from the actual current head. In upgrade(), call app.extensions.migration.upgrade() once, inside the PostgreSQL transaction. Freeze that module with the revision. Existing projects without Alembic can call migration.apply(conn, grants=True) inside engine.begin() once. This creates a new hf schema. Reapplying to an occupied schema fails. No startup DDL, schema drops or changes to the original tables occur.
3. Use app.extensions.database.metadata(engine) after migration. Provision the verified identity mapping through sync_principal(conn, meta.tables["hf.principal"], uid=..., role=..., department=..., taluka=..., enabled=...) from the trusted identity writer. Give this writer scoped INSERT/UPDATE on hf.principal. Synchronize deactivation, changed scope and OFFICER mapping before accepting traffic. The ordinary API role cannot self-provision. One district per database is assumed.
4. In a controlled write pause, normalize actual V1 records into v1.Department, v1.Category and v1.OpenCase. Call v1.load_v1(conn, meta, actor=..., departments=..., categories=..., open_cases=...) within engine.begin(). This function expects a complete single import and rejects repeat activation. Preserve original timestamps, actual deadlines, review flags, answers and reminder state. Reconcile row counts and IDs. Only open cases are copied. Old history, attachments, resolved tickets and audit rows remain authoritative in V1 and require host read adapters for a combined timeline. No policy test rows go into rag_cases.
5. Bind the host before the frontend catch-all. This is a wiring template. Replace the names on the right with the actual verified dependencies and deterministic offline functions. The C030 rule must return a bool from trusted host logic. The original evidence check accepts a case dictionary and Evidence input and must return true to permit V1/V2 evidence. Missing evidence integration fails closed.

```python
from .extensions.integration import install

install(
    app,
    engine=engine,
    current_user=get_current_user,
    user_id=lambda user: user.id,
    sensitive_override=is_c030_sensitive,
    legacy_evidence=check_original_evidence,
)
```

6. Confirm anonymous access receives 401. Inspect /extensions/docs and /extensions/openapi.json. The temporary mount keeps all original URLs available. Route existing submit, timeline, dispute and officer handlers to one authoritative service before enabling writes. Disable parallel writes to the old tables. Preserve /api/grievances/draft/audio, multilingual response flags, XSS escaping, API_BASE and the existing session flow. Do not silently switch clients to different payloads.
7. Keep HF_DEMO unset and hf.config.shift_hours zero outside isolated tests. Run reminder and deadline checks every minute as an authorized scheduler, draining 100 per call. Use migration.dispatch(worker_engine) until zero for synthetic receipts. Existing signed webhooks must remain mock-only. Do not add real destinations. To roll back, pause writes, reconcile new events into the V1 adapter, switch routing back and retain the extension tables and evidence.

## Tables and workflows

| V1 owner | Extension responsibility |
|---|---|
| database.py | versions, config, departments, fields, categories, required, local_rules. Snapshot activation locks config, validates the full bundle, rechecks every open case and records a version digest. The single active pointer changes within the same transaction. |
| security.py | principal, limits, security_events. The host authenticates. The server checks current role and scope for each authorized request. |
| schemas.py and main.py | cases, private_reports, drafts, events. Request bodies use Pydantic. Summaries omit report text, answers and citizen IDs. |
| Officer workflows | tasks, dependencies, transfers. Water and Electricity can start together. Roads references Water. A blocked transfer to a previously visited department locks that task for senior assignment. |
| Evidence | media, evidence. Only a trusted scanner inserts case-bound receipts. Proof must match policy version and reopening cycle. The reviewer must differ from the author. |
| rag_store.py | Original 800 records remain untouched. locality_codes gates read-time hotspot proposals. No history import or automated repair decisions. |
| webhooks.py | outbox and mock_notifications assign one delivery ID per event. A mock event receipt is recorded in PostgreSQL. |
| agents.py | agent_boundary.untrusted and advisory isolate text and accept a single known category. The deterministic C030 rule runs before suggestions and again on submission. |

The seven compatibility views are grievance_tasks, task_transfers, evidence_submissions, citizen_drafts, simulated_clock, escalation_events and hotspot_clusters. They expose existing relations without a second event ledger. Hotspots are computed and bounded to 2,000 cases. The API filters by authorization before grouping. Approved locality labels must be loaded by a trusted writer. A repeat at least seven days after an earlier resolution is a recurrence candidate. Reports in a 72-hour burst are provisionally grouped. Uncertainty remains explicit.

## Roles and contracts

| Actor | Authorized workflow |
|---|---|
| CITIZEN | Save and edit private drafts, confirm a submission, answer requested questions, read own timeline and dispute a resolution. |
| DUTY_OFFICER | Work own department and taluka, accept linked work, transfer tasks, submit proof and resolve eligible cases after review. |
| SUPERVISOR | Same jurisdiction, independent review, level one escalations and scoped analytics. |
| SENIOR_OFFICER | District scope, loop reassignment, level two escalation and human intervention. |
| POLICY_ADMIN | Activate and audit policies, inspect sanitized security events and run scheduled checks. No access to operational case details. |

Use docs/runtime-openapi.json as the machine-readable delta. The server prefix is /extensions. All paths below are relative to it.

* POST /api/admin/policy-versions/activate accepts version_id and four multipart files named department_directory, fields, grievance_category_master and local_rules. Send V2, V3 and V4 in order. Repeating identical content returns noop. Invalid rows receive a sanitized 422. Existing privacy and human review flags are sticky. Level zero deadlines are recalculated from submission. Active higher-level timers survive policy changes.
* POST /api/grievances/submit requires a UUID Idempotency-Key. A replay returns the current case under the original ID. A different body with the same key returns 409. Use the latest case rev for every update. Refresh on 409. Cursor reads use after for cases, transfers and timelines and before for security events.
* Tasks start READY or BLOCKED. Advance READY → IN_PROGRESS → DONE. Every required task must be complete, missing answers supplied and the latest proof approved before resolution. A dispute reopens the same ID, increments the proof cycle and changes responsibility. Levels 1 and 2 use the active policy hours or 24 and 12 by default. Level 3 requires human attention. No response never constitutes approval.
* Task ownership is a role and department queue. Wire actual named duty roster assignment in V1. Only redacted task projections should be passed to another department. Never put citizen contact details in a task title.

## Security, scale and deployment gates

Per authenticated subject per fixed minute the database permits 120 reads, 30 ordinary writes, 10 chat requests and 8 activations. A 429 includes Retry-After. Body limits are 32 KiB for ordinary mutations and 1,100,000 bytes for policy activation with a 256 KiB cap per CSV. Add gateway pre-authentication IP quotas, TLS, request timeouts, CORS allowlists, CSRF protection for cookie clients, redacted exception logging and concurrency caps. Protect /extensions/docs at the gateway if needed. Use managed keys, encrypted backups, retention schedules and restore rehearsals. Application scope checks assume trusted backend credentials.

Keep transactions short. The host authentication dependency must release its connection before extension processing or reserve capacity for both checkouts. Budget total pool capacity across Render replicas. Bound waits, clean old limits and watch 429/503 counts, overdue cases, queue lag, lock time and activation duration. Snapshot changes serialize through config. Benchmark open-case re-evaluation and linear pHash search before a large rollout. Stage bulk recomputation with revision checks if required.

Only attach a fast, tool-free local advisor to install(local_advisor=...). It takes instruction and enclosed JSON strings and returns a category_id dictionary. The basic fallback recognizes leaks and potholes. Connect the host multilingual pipeline separately. Authorize and scrub RAG snippets before agent_boundary.advisory. Keep Gemini calls outside database transactions. Retain Langfuse _scrub and disable raw prompt capture. Model output cannot perform writes. Human verification remains mandatory.

Object storage, image decoding, malware scanning, crop checks, EXIF and GPS extraction and a private reviewer interface are external scanner responsibilities. Store private originals by receipt ID. Persist vetted SHA-256, pHash and signal codes via hf_scanner. The API compares prior hashes, flags near matches and rejects approval for missing timestamps, unclear images, exact reuse and time or location mismatch. It does not infer fraud. Actual V1 authentication, deployed integrations, production load and real photographs have not been tested.

## Reproduce

From backend with a disposable local PostgreSQL cluster, set TEST_DSN to a maintenance database whose test login may create databases. The runner creates and drops a uniquely named test database. For restricted-role testing precreate the three roles above, grant the test login SET ROLE access, and set HF_TEST_GRANTS=1. Never use a live database.

```sh
python -m pip install -r requirements-extensions-test.txt
python export_extensions.py
PYTHONPATH=. python tests/run_extensions.py /absolute/path/HackFusion_Policy_Updates.zip
```

If tests is not a Python package, run the test script with backend on PYTHONPATH. See docs/test-results.txt for observed checks. The batch assertions cover known department references and protected review, not a full golden answer comparison.
