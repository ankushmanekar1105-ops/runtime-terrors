# Runtime Terrors — Extracted Project Architecture

This repository was scaffolded from `hackfusion4-agentic-redressal-secured` as a clean starting point for the **Runtime Terrors** HackFusion 4.0 rebuild (all 7 Extensions + V2–V4 live policy updates).

## Folder Structure

```text
runtime terrors/
├── .env                  # Local secrets (gitignored — NEVER commit)
├── .env.example          # Env var template
├── .env.local            # Neon CLI pulled env (gitignored)
├── .gitignore            # Protects .env*, .neon, *.db, chroma_db/, venv/, node_modules/
├── .neon                 # Neon project link metadata (gitignored)
├── ARCHITECTURE.md       # This file
├── README.md             # Quickstart guide
├── render.yaml           # Render deployment Blueprint
├── run.py                # Standard Python launcher (backend / frontend / test)
├── neon.ts               # Neon branch config
├── package.json          # Neon CLI deps (@neon/config, @neon/env)
├── docs/
│   └── api.contract.md   # REST API contract
├── data/                 # One-time seed CSVs (category master, dept dir, 800 history rows, demo auth)
├── frontend/             # Complete copied single-page frontend (index.html)
└── backend/
    ├── requirements.txt
    ├── Procfile
    ├── venv/             # Copied Python virtual environment (gitignored)
    ├── chroma_db/        # Local vector cache (gitignored)
    ├── *.db              # Local SQLite DBs (gitignored)
    ├── tests/
    └── app/              # Concise architecture blueprints (NOT full copied implementations)
        ├── __init__.py
        ├── database.py   # SQLAlchemy schema blueprint
        ├── security.py   # Salted bcrypt + pepper + stateless JWT blueprint
        ├── rag_store.py  # TF-IDF + PostgreSQL rag_cases blueprint
        ├── agents.py     # 5-stage multilingual agent pipeline blueprint
        ├── schemas.py    # Pydantic contract summary
        ├── webhooks.py   # HMAC-SHA256 signed webhook blueprint
        └── main.py       # FastAPI routes, lifespan, RBAC & Swagger HTTPBearer blueprint
```

## Core Architecture (Baseline)
- **Database:** PostgreSQL (Neon/Supabase) via SQLAlchemy 2.0 + `psycopg` v3; SSL enforced automatically on remote hosts; `pg_advisory_lock` prevents multi-worker seeding races.
- **Auth & Security:** Explicit per-user 128-bit hex `salt` + optional `AUTH_PEPPER` → HMAC-SHA256 pre-hash → adaptive `bcrypt` (`rounds=12`). Stateless JWT (`PyJWT`, `HS256`) with FastAPI `HTTPBearer` for `/docs`.
- **AI Pipeline:** Free-tier Gemini (`gemini-2.5-flash` with failover) + offline typo-tolerant weighted rule fallback (`C030` sensitive override, 3-step multilingual locality extraction with landmark stripping, `ai_offline` / `draft_source` / localized `ai_warning`).
- **RAG:** Lightweight in-memory TF-IDF cosine index persisted in PostgreSQL `rag_cases` (uses original 800 history rows + newly resolved officer tickets).
- **Webhooks:** Async background HTTP POST via `httpx` signed with `X-Webhook-Signature: sha256=<hmac>`.
- **Observability:** Langfuse `@observe` spans with recursive PII scrubbing (`_scrub()`).
- **Frontend:** Complete copy of `frontend/index.html` with English/Marathi/Hindi UI, Web Speech API deduplicated mic dictation, audio file upload (`POST /api/grievances/draft/audio`), AI offline amber warning banner, XSS escaping, and auto-detected `API_BASE`.

## Environment Variables Required
- `DATABASE_URL` (Neon/Supabase PostgreSQL URI)
- `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `JWT_EXPIRE_MINUTES`, `AUTH_PEPPER`, `BCRYPT_ROUNDS`
- `GEMINI_API_KEY`, `GEMINI_MODEL`
- `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`
- `WEBHOOK_SECRET`, `DEFAULT_MOCK_WEBHOOK_URL`, `WEBHOOK_TIMEOUT_SECONDS`
- `CORS_ORIGINS`

## Target Upgrade: HackFusion 4.0 Extensions (01–07) & V2–V4 Policy Updates
1. **Ext 01 — Live Policy & Schema Changes:** Atomic activation of `V2`/`V3`/`V4` CSV snapshots (`department_directory`, `grievance_category_master`, `local_rules`, `fields`), reject invalid updates (`invalid_V3/*`), never import `policy_cases.csv`, re-evaluate open cases preserving original ID & submission date.
2. **Ext 02 — Prompt Injection Guard:** Wrap citizen text & RAG output in `<UNTRUSTED_REPORT>`, enforce tool/policy firewall, log blocked attempts in `security_events`.
3. **Ext 03 — Department Dependencies & Hand-off Loops:** Linked `grievance_tasks` DAG (parallel vs blocked), detect `A → B → A` loops in `task_transfers`, escalate to `SENIOR_OFFICER`.
4. **Ext 04 — Field Verification & Anti-Spoofing:** `evidence_submissions` with `SHA-256`, perceptual hash (`imagehash` + `Pillow`), EXIF GPS/time checks, optional Gemini Vision diff; doubtful → human review.
5. **Ext 05 — Silent Citizens & Poor Connectivity:** `citizen_drafts` save/resume, `Idempotency-Key` on submit, reminders, silence never equals consent.
6. **Ext 06 — Recurring Hotspots & Root Causes:** Separate `SINGLE_INCIDENT` bursts from `RECURRING_HOTSPOT` patterns across months in `hotspot_clusters`.
7. **Ext 07 — Reopening & Escalating Missed Deadlines:** 3-tier RBAC (`DUTY_OFFICER → SUPERVISOR → SENIOR_OFFICER`), `escalation_hours` from V4, `UNIQUE(trigger_key)` in `escalation_events`, `simulated_clock` for demo.
