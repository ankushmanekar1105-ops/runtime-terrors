<div align="center">

# 🏛️ Sukrut — AI-Powered Grievance Redressal System

### HackFusion 4.0 · Team **Runtime Terrors**

*Multilingual, policy-adaptive, offline-ready civic grievance redressal with intelligent duty-officer routing, a single Global Supervisor, multi-department DAG orchestration, anti-spoofing evidence checks, and privacy-first Langfuse observability.*

<p>
  <img src="https://img.shields.io/badge/HackFusion-4.0-1d4ed8?style=for-the-badge" alt="HackFusion 4.0">
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/FastAPI-0.115%2B-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/PostgreSQL-Neon_Lakebase-4169E1?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL">
  <img src="https://img.shields.io/badge/Gemini-GenAI-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white" alt="Gemini">
  <img src="https://img.shields.io/badge/Langfuse-Observability-000000?style=for-the-badge" alt="Langfuse">
  <img src="https://img.shields.io/badge/Backend_Tests-58%2F58_PASS-116329?style=for-the-badge" alt="Backend Tests">
  <img src="https://img.shields.io/badge/Chrome_UI_Tests-11%2F11_PASS-116329?style=for-the-badge" alt="Chrome UI Tests">
</p>

<p>
  <a href="LIVE_FRONTEND_URL"><img src="https://img.shields.io/badge/🌐_Live_Frontend-Replace_URL-2563eb?style=flat-square" alt="Live Frontend"></a>
  <a href="https://hackfusion04.onrender.com"><img src="https://img.shields.io/badge/⚙️_Backend_API-Render-0d9488?style=flat-square" alt="Backend API"></a>
  <a href="https://hackfusion04.onrender.com/docs"><img src="https://img.shields.io/badge/📖_API_Docs-Swagger-16a34a?style=flat-square" alt="API Docs"></a>
  <a href="LANGFUSE_PUBLIC_URL"><img src="https://img.shields.io/badge/📊_AI_Observability-Langfuse_(Restricted)-111827?style=flat-square" alt="Langfuse"></a>
  <a href="DEMO_VIDEO_URL"><img src="https://img.shields.io/badge/🎥_Demo_Video-Replace_URL-dc2626?style=flat-square" alt="Demo Video"></a>
  <a href="Runtime_Terrors/04_Test_Cases/Test_Cases.pdf"><img src="https://img.shields.io/badge/📋_Test_Reports-PDF-7c3aed?style=flat-square" alt="Test Reports"></a>
  <a href="Runtime_Terrors/05_Presentation/Project_Presentation.pptx"><img src="https://img.shields.io/badge/📑_Presentation-20_Slides_PPTX-d97706?style=flat-square" alt="Presentation"></a>
</p>

</div>

---

## 📑 Table of Contents

- [1. Project Overview](#-1-project-overview)
- [2. Problem Statement](#-2-problem-statement)
- [3. Our Solution](#-3-our-solution)
- [4. Key Features](#-4-key-features)
- [5. All Seven HackFusion Extensions (E1–E7)](#-5-all-seven-hackfusion-extensions-e1e7)
- [6. Langfuse — AI Observability](#-6-langfuse--ai-observability)
- [7. Live Deployment](#-7-live-deployment)
- [8. Technology Stack](#-8-technology-stack)
- [9. System Architecture](#-9-system-architecture)
- [10. Complete Grievance Workflows](#-10-complete-grievance-workflows)
- [11. User Roles & Permissions](#-11-user-roles--permissions)
- [12. Application Screenshots](#-12-application-screenshots)
- [13. Project Folder Structure](#-13-project-folder-structure)
- [14. Installation & Local Setup](#-14-installation--local-setup)
- [15. Environment Variables](#-15-environment-variables)
- [16. Testing & Quality Assurance](#-16-testing--quality-assurance)
- [17. Security & Reliability](#-17-security--reliability)
- [18. Innovation & Highlights](#-18-innovation--highlights)
- [19. Limitations & Future Scope](#-19-limitations--future-scope)
- [20. Team & Hackathon Details](#-20-team--hackathon-details)
- [21. Documentation & Quick Links](#-21-documentation--quick-links)

---

## 1. Project Overview

- **AI-powered multilingual intake:** Citizens file complaints in **English, Hindi, or Marathi** via text or voice; complaints are PII-masked and translated before routing.
- **Intelligent automatic assignment:** Confident, valid, policy-aligned complaints auto-assign directly to the **least-loaded active Duty Officer** in the right department.
- **Single active Global Supervisor:** Uncertain, low-confidence, AI-failed, invalid/inactive-department, no-officer, conflicting, incorrect-assignment, and escalated cases route to **one centralized Global Supervisor** enforced by a database partial unique index.
- **Multi-department coordination:** Compound complaints (e.g., burst pipe damaging road and streetlight) split into linked DAG tasks with prerequisites and hand-off loop escalation.
- **Evidence verification & anti-spoofing:** Deterministic computer vision (`SHA-256`, `pHash`/`dHash`, crop/rotation/brightness checks, structural diff, EXIF/GPS/time) + optional Gemini Vision assist with a **5-attempt escalation cap**.
- **Dynamic live policies:** Admins modify departments, SLAs, and required complaint fields at runtime (**zero restart**), preserving original `grievance_id`, submission timestamp, and history.
- **Offline-first accessibility:** Service Worker + IndexedDB queue with unique `Idempotency-Key` auto-retries when internet returns without creating duplicates.
- **Recurring hotspot detection & SLA accountability:** Separates repeat failures from one-off bursts, preserves dispute reopening on the same ID, and advances an automated escalation ladder.
- **Privacy-first Langfuse observability:** Traces 7 AI/workflow stages with `capture_input=False`, `capture_output=False`, and recursive PII scrubbing.

---

## 2. Problem Statement

- Manual complaint classification creates bottlenecks and misrouted tickets.
- Incorrect department assignment forces citizens to wait or re-file.
- Static rules require code changes and restarts when local SLAs or forms change.
- Lack of transparency leaves citizens unable to track progress or deadlines.
- Department hand-off loops bounce unresolved complaints endlessly (`A → B → A`).
- Repeated infrastructure failures go unnoticed across isolated tickets.
- Spoofed, reused, or unchanged repair photos allow premature ticket closure.
- Poor connectivity causes dropped or duplicate submissions.
- Unanswered citizen follow-ups stall or wrongly close active complaints.
- Missed resolution deadlines lack automated escalation and accountability.
- Prompt injections and untrusted complaint text can manipulate naive AI agents.
- Opaque AI decisions are hard to trace, debug, or audit safely.

---

## 3. Our Solution

| Real-World Problem | How Sukrut Solves It |
|---|---|
| Manual & inaccurate routing | Gemini classification + active policy rules auto-assign clean cases to least-loaded dept Duty Officers; uncertain cases go to the Global Supervisor |
| Changing local rules & forms | Immutable `V1→V4` snapshots + instant `live-patch` endpoint update SLA, dept, and required fields with zero restart |
| Prompt injection & PII leaks | Untrusted data boundary framing, `mask_pii()`, RBAC enforced independently of AI, and append-only `security_events` |
| Multi-dept hand-off loops | Linked `DepartmentTask` DAG, DFS cycle guard, unchanged `A→B→A` / `A→B→C→A` detection, and mandatory Senior Officer escalation |
| Spoofed repair evidence | Deterministic hash/pHash/dHash/crop/rotation/EXIF/GPS verification + 5-attempt cap + blocked reassignment to offending officer |
| Poor internet connectivity | App-shell Service Worker + IndexedDB offline queue + `Idempotency-Key` deduplication (exactly 1 grievance) |
| Silent citizens | Scheduled reminders & urgent escalations; citizen silence **never** auto-closes a complaint |
| Recurring failures | Spatial/temporal hotspot clustering separating single-incident bursts from recurring root causes |
| Missed deadlines & disputes | Dispute reopening on the same ID + automated multi-level SLA escalation ladder |
| Opaque AI decisions | 7 instrumented Langfuse `@_safe_observe` stages with recursive PII scrubbing + database `audit_logs` & `assignment_history` |

---

## 4. Key Features

### 👤 Citizen Features
- Direct mobile + 4-digit PIN registration/login with Bearer JWT auth (`409` on duplicate mobile).
- Text & voice complaint submission (English / Hindi / Marathi) with automatic translation.
- Image/evidence upload persisted to S3-compatible object storage (Neon Object Storage via `boto3`).
- Unique grievance reference (`GRV-YYYY-NNNN`), tracking page, and full timeline.
- Draft saving, offline IndexedDB queue, and automatic retry on reconnect.
- Dynamic missing-field answer submission after live policy changes.
- Resolution feedback, dispute reopening on the same ID, and reply to officer follow-ups.

### 🤖 AI-Powered Features
- Natural-language complaint classification, summary, priority, and department suggestion.
- TF-IDF RAG precedent lookup (`rag_store.py`) with poisoned-record sanitization.
- Automatic policy-aware routing with honest `ai_confidence` (never fabricated when unavailable).
- Deterministic + optional Gemini Vision before/after evidence verification.
- Recurring hotspot clustering with human-reviewable root-cause suggestions.
- Privacy-safe Langfuse tracing across 7 AI & workflow stages.
- Graceful deterministic fallback when `GEMINI_API_KEY` is offline or unavailable.

### 🛡️ Policy Admin Features
- Global Supervisor creation, duplicate block (`409`), safe replacement, and legacy supervisor migration.
- Duty Officer creation (mandatory valid active department validation) & department active/inactive toggle.
- Instant **Live Policy & Schema Update** (`live-patch`) with **3 strict scopes** (Individual Grievance Override with confirmation preview, Category + Taluka, Category-wide) & `V1→V4` CSV snapshot validation/activation.
- Side-by-side policy diff comparison, affected-case impact view, and isolated demo reset (`HF_DEMO_RESET=1`).
- Senior Officer invitation with WhatsApp/Email activation links & MFA enrollment.
- Security & prompt-injection audit event viewer (`security_events`).

### 🧭 Global Supervisor Features
- **Single active Global Supervisor** (`department_id = None`), enforced at DB level (`uq_single_active_global_supervisor`).
- **10-tab dashboard:** Pending Manual Assignment, Unclassified, Department Conflicts, Incorrect Assignments, Hand-off Loop Alerts, No Available Officer, Escalated Complaints, All Complaints, Department Workload, Assignment History.
- Dynamic **Target Department → Duty Officer** dropdowns showing active load & availability.
- Cross-department manual assignment/reassignment with remarks, optimistic concurrency (`expected_rev`), and preserved SLA deadline.
- Invite Duty Officers for any valid department; cannot bypass mandatory E3 Senior Officer loop escalation.

### 🔧 Duty Officer Features
- Department-specific workbench showing auto-assigned and supervisor-assigned complaints.
- Status updates, resolution notes, SOP guidance, and citizen follow-up/reminder actions.
- Before/after repair photo upload with live `Attempt X / 5 — Y remaining` feedback and lock protection.
- **"Report Incorrect Assignment"** action sending ownership conflict to the Global Supervisor.
- Linked multi-department task updates, verification submission, and progress-tracked transfers.

### 🎖️ Senior Officer Features
- District-wide oversight of all complaints, escalations, and department/taluka breakdowns.
- Mandatory escalation owner and override UI for E3 hand-off loops (`resolve-loop`).
- Independent field evidence review, hotspot root-cause approval, and supervisor invitation management.

---

## 5. All Seven HackFusion Extensions (E1–E7)

| Extension | Feature | Implementation | UI Tested (Chrome) | Status |
|---|---|---|---|---|
| **E1** | Live Policy, Schema & Individual Grievance Override (`V1→V4` + `live-patch` + `GRIEVANCE` scope) | `extensions/policy.py`, `main.py`, `app.js` | ✅ `UI-E1` (×2) + `UI-E1G` | **PASS** |
| **E2** | Adversarial Inputs & Prompt Injection | `security_guard.py`, `agents.py` | ✅ `UI-E2` (×2 runs) | **PASS** |
| **E3** | Department Dependencies & Hand-off Loops | `task_service.py`, `tasks.js` | ✅ `UI-E3` (×2 runs) | **PASS** |
| **E4** | Field Verification, Anti-Spoofing & 5-Attempt Cap | `evidence_verifier.py`, `routing_service.py`, `evidence.js` | ✅ `UI-E4` (×2 runs) | **PASS** |
| **E5** | Silent Citizens & Poor Connectivity | `connectivity_service.py`, `offline.js` | ✅ `UI-E5` (×2 runs) | **PASS** |
| **E6** | Recurring Hotspots & Possible Root Causes | `hotspot_service.py`, `hotspots.js` | ⏳ Smoke test only (`4/4` backend) | **PASS (Smoke)** |
| **E7** | Reopening & Escalating Missed Deadlines | `connectivity_service.py`, `main.py` | ⏳ Smoke test only (`3/3` backend) | **PASS (Smoke)** |
| **Global Sup** | Single Global Supervisor & Intelligent Routing | `database.py`, `routing_service.py`, `main.py`, `officers.js` | ✅ `GS-UI-01/02`, `DEMO-1–3` | **PASS** |

<details>
<summary><b>Expand Extension Details (E1–E7)</b></summary>

- **E1 — Live Policy, Schema & Individual Grievance Override:** Runtime department reassignment, SLA reduction/extension, taluka-specific overrides, dynamic required fields, `V2→V3→V4` sequential conversion, atomic rejection rollback, digest idempotency, past-due `sla_breach_risk` flagging, **individual single-grievance rescheduling/override** (`GRIEVANCE` scope with confirmation preview, `grievance_override_history`, `expected_rev`, `idempotency_key`, closed-case `409`, bulk protection), and full preservation of `grievance_id`, timestamps, and history.
- **E2 — Adversarial Inputs & Prompt Injection:** Untrusted boundary framing for complaint & RAG text, unauthorized admin/closure instruction neutralization, `mask_pii()` scrubbing, RBAC enforced independently of AI, and append-only `security_events`.
- **E3 — Department Dependencies & Hand-off Loops:** Multi-department decomposition (Water & Electricity parallel, Road blocked until Water completes), DFS cycle guard, verification lifecycle, unchanged `A→B→A` & `A→B→C→A` loop detection, transfer lock, and mandatory Senior Officer escalation.
- **E4 — Field Verification & Anti-Spoofing:** SHA-256 + pHash/dHash + 90°/180°/270° rotation + 7 crop boxes + structural correlation/NMAE + EXIF timestamp/GPS/blur/darkness checks. Missing EXIF/blur/dark treated as `UNCERTAIN` (not fraud). 5th suspicious attempt blocks officer, sets `E4_MAX_EVIDENCE_ATTEMPTS_EXCEEDED`, escalates to Global Supervisor, and blocks reassignment back to that officer.
- **E5 — Silent Citizens & Poor Connectivity:** Server & IndexedDB draft recovery, offline submission queuing, automatic reconnect retry with `Idempotency-Key`, simulated-clock reminder sweep deduplication (`sent_at=effective_now`), urgent escalation, and silence ≠ auto-close.
- **E6 — Recurring Hotspots:** Distinguishes single-incident bursts from recurring spatial/temporal clusters, preserves missing-GPS uncertainty, and requires officer review (`APPROVED`/`REJECTED`/`MODIFIED`).
- **E7 — Reopening & Escalating Missed Deadlines:** Reopens disputed complaints on the exact same `grievance_id`, advances the multi-tier escalation ladder (`Duty Officer → Supervisor → Senior Officer → Human Intervention`) with idempotent checks and full history.

</details>

---

## 6. Langfuse — AI Observability

**Langfuse** is integrated into Sukrut to make AI classification, precedent retrieval, evidence verification, and hotspot analysis observable and auditable **without** leaking citizen PII.

- **Access:** [Langfuse Dashboard (`LANGFUSE_PUBLIC_URL`)](https://cloud.langfuse.com) — *Restricted access (requires authorized Langfuse login unless a public share link is configured).*
- **Verified Instrumented Spans (7 actual `@_safe_observe` decorators in source):**

| Trace / Span Name | Module | Purpose |
|---|---|---|
| `01_Conversational_Intake_Agent` | `backend/app/agents.py` | Traces complaint intake, classification & drafting |
| `02_Case_Memory_RAG_Agent` | `backend/app/agents.py` | Traces TF-IDF precedent retrieval |
| `03_Duplicate_Clustering_Agent` | `backend/app/agents.py` | Traces duplicate incident clustering |
| `04_Policy_And_Safety_Gatekeeper` | `backend/app/agents.py` | Traces policy & safety gating decisions |
| `05_Autonomous_Action_Dispatcher` | `backend/app/agents.py` | Traces webhook & action dispatch |
| `04_Field_Evidence_Verification` | `backend/app/evidence_verifier.py` | Traces E4 evidence verification runs |
| `06_Recurring_Hotspot_Analysis` | `backend/app/hotspot_service.py` | Traces E6 recurring hotspot analysis |

- **Privacy Contract:** Uses `capture_input=False, capture_output=False` with recursive `_scrub()` (`mask_pii()`), gracefully no-ops when keys are unset, and calls `flush()` / `shutdown()` on FastAPI shutdown.
- **Env Vars:** `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` (default: `https://cloud.langfuse.com`).
- **Note:** Only tracing/flush/privacy-scrubbing implemented in `agents.py`, `evidence_verifier.py`, `hotspot_service.py`, and `main.py` are claimed here; raw private complaint payloads and secret keys are never committed.

```mermaid
flowchart LR
    A["Complaint / Evidence / Hotspot Request"] --> B["FastAPI Route"]
    B --> C["PII Masking (_scrub / mask_pii)"]
    C --> D["@_safe_observe Span"]
    D --> E["Gemini Flash / Deterministic Engine"]
    E --> F["Langfuse Client (flush on shutdown)"]
```

---

## 7. Live Deployment

| Service | Platform | Live URL | Status |
|---|---|---|---|
| **Frontend** | Static SPA (replace with live host) | [LIVE_FRONTEND_URL](https://ankushmanekar1105-ops.github.io/runtime-terrors/frontend/index.html) | Placeholder — add verified URL |
| **Backend API** | Render (`render.yaml`, `rootDir: backend`) | [https://hackfusion04.onrender.com](https://hackfusion04.onrender.com) | Configured in `frontend/js/config.js` (free tier may cold-start) |
| **API Docs (Swagger)** | Render (FastAPI) | [https://hackfusion04.onrender.com/docs](https://hackfusion04.onrender.com/docs) | Derived from live backend |
| **AI Observability** | Langfuse Cloud | [LANGFUSE_PUBLIC_URL](https://cloud.langfuse.com) | Restricted access — requires credentials/public share link |
| **Database** | PostgreSQL (Neon Lakebase) | *Private* | Not publicly exposed |
| **Object Storage** | Neon Object Storage (S3-compatible) | *Private* | Authenticated proxy / presigned URLs |

<div align="center">
  <a href="LIVE_FRONTEND_URL"><img src="https://img.shields.io/badge/🚀_Visit_Live_Application-LIVE__FRONTEND__URL-1d4ed8?style=for-the-badge" alt="Visit Live Application"></a>
</div>

---

## 8. Technology Stack

| Category | Technology (Verified from Repo) |
|---|---|
| **Frontend** | HTML5, CSS3, Vanilla JavaScript SPA, Service Worker (`sw.js`), IndexedDB (`offline.js`) |
| **Backend** | Python 3.12+ (tested 3.14.2), FastAPI (`>=0.115.0`), Uvicorn (`>=0.32.0`), Pydantic v2 |
| **Database & ORM** | PostgreSQL (Neon Lakebase, `psycopg[binary]`), SQLite WAL (local tests), SQLAlchemy 2.0, Alembic (`0001→0008`) |
| **AI / LLM & RAG** | Google GenAI (`google-genai`, Gemini Flash), Groq Whisper fallback (optional), TF-IDF RAG (`rag_store.py`) |
| **Image / CV** | `Pillow`, `imagehash` (`pHash`/`dHash`, rotation/crop/EXIF/GPS/structural diff) |
| **Authentication & Security** | `PyJWT`, `bcrypt` (salted + peppered), `cryptography` (Fernet-encrypted TOTP MFA), rate limiting |
| **AI Observability** | `langfuse` (`>=3.0.0`) with PII-scrubbed `@_safe_observe` spans |
| **Background Jobs & Webhooks** | `asyncio` reminder scheduler loop (`1800s`), HMAC-SHA256 outbound webhooks (`httpx`) |
| **Cloud Storage** | `boto3` S3-compatible client (Neon Object Storage, path-style SigV4) + local fallback |
| **Deployment** | Render (`render.yaml`), static hosting (GitHub Pages / local `http.server`) |
| **Testing** | `pytest`, FastAPI `TestClient`, `httpx`, Playwright (real Google Chrome) |
| **Version Control** | Git & GitHub |

---

## 9. System Architecture

![Sukrut System Architecture](Runtime_Terrors/02_Documentation/Architecture_Diagram.png)

```mermaid
flowchart LR
    subgraph FE["Frontend SPA (HTML/CSS/JS + PWA)"]
        C["Citizen Portal"]
        GS["Global Supervisor (10 Tabs)"]
        DO["Duty Officer Workbench"]
        SO["Senior Officer Console"]
        PA["Policy Admin Console"]
        SW["Service Worker + IndexedDB"]
    end

    subgraph BE["FastAPI Backend"]
        API["REST API (main.py)"]
        SEC["Auth / RBAC / E2 Security Guard"]
        TR["Translation & RAG Store"]
        BG["Reminder Scheduler & Webhooks"]
    end

    subgraph ENG["Core Engines"]
        RT["Routing & Global Supervisor"]
        E1["E1 Live Policy Engine"]
        E3["E3 Task DAG & Loop Guard"]
        E4["E4 Evidence Verifier"]
        E57["E5/E7 Reminders & Escalation"]
        E6["E6 Hotspot Engine"]
    end

    subgraph DATA["Data, Storage & AI"]
        DB["PostgreSQL (Neon) / SQLite WAL"]
        S3["S3 Object Storage (boto3)"]
        AI["Google Gemini Flash"]
        LF["Langfuse Observability"]
    end

    C & GS & DO & SO & PA --> API
    SW --> API
    API --> SEC & TR & BG
    API --> RT & E1 & E3 & E4 & E57 & E6
    RT & E1 & E3 & E57 & E6 --> DB
    E4 --> S3 & AI
    TR & E6 --> LF
```

---

## 10. Complete Grievance Workflows

### 10.1 Automatic vs. Global Supervisor Manual Assignment
```mermaid
flowchart TD
    A["Citizen submits complaint"] --> B["Translate & mask PII + E2 security check"]
    B --> C["Evaluate active E1 policy & E3 multi-dept tasks"]
    C --> D{"Valid, active dept,\nconfident AI & eligible officer?"}
    D -- "Yes" --> E["Auto-assign to least-loaded\nDuty Officer in dept"]
    D -- "No / Uncertain / Conflict" --> F["Route to Single Global Supervisor"]
    F --> G["Supervisor selects Dept\n& filters Duty Officers"]
    G --> H["Manual assign + AssignmentHistory"]
    E & H --> I["Duty Officer works case & updates tracking"]
```

### 10.2 Multi-Department Coordination (E3), Evidence (E4) & Escalation (E7)
```mermaid
flowchart LR
    M["Burst Pipe + Road + Lamp"] --> W["Water (D002): READY"]
    M --> EL["Electricity (D005): READY"]
    W --> RD["Road (D001): BLOCKED until Water done"]
    EL -->|"Unchanged A->B->A loop"| ESC["Locked & Escalated to Senior Officer"]
```

```mermaid
flowchart LR
    U["Duty Officer uploads Before/After"] --> CV["SHA-256 + pHash/dHash + Crop/Rotate + EXIF/GPS"]
    CV -->|"PLAUSIBLE"| HR["Human Review Queue"]
    CV -->|"UNCERTAIN (missing EXIF/blur/dark)"| HR
    CV -->|"SUSPICIOUS"| ATT["Attempt X/5 recorded"]
    ATT -->|"Attempt 5/5"| LOCK["Block officer & escalate to Global Supervisor"]
```

```mermaid
flowchart LR
    D["Dispute / Missed SLA"] --> R["Reopen SAME grievance_id"]
    R --> L1["Level 1: Supervisor"]
    L1 --> L2["Level 2: Senior Officer"]
    L2 --> L3["Level 3: Human Intervention Required"]
```

---

## 11. User Roles & Permissions

| Capability | Citizen | Duty Officer | Global Supervisor | Senior Officer | Policy Admin |
|---|:---:|:---:|:---:|:---:|:---:|
| File & track own complaints / offline queue | ✅ | — | — | — | — |
| Answer dynamic missing fields & reopen disputed cases | ✅ | — | — | — | — |
| Department mandatory on account creation | — | ✅ | ❌ (Global, `NULL`) | ❌ | ❌ |
| Only **1 active** account enforced by DB | — | — | ✅ | — | — |
| Receive auto-assigned complaints directly | — | ✅ (own dept) | — | — | — |
| Upload E4 repair evidence (5-attempt cap) | — | ✅ | — | — | — |
| Report Incorrect Assignment | — | ✅ | — | — | — |
| View complaints across ALL departments | — | — | ✅ | ✅ | Metadata only |
| Assign/reassign to any valid active dept's Duty Officer | — | — | ✅ | ✅ | — |
| Override E3 hand-off loop escalation lock | — | — | — | ✅ | — |
| Apply live policy/schema updates (`V1→V4` / `live-patch`) | — | — | — | — | ✅ |
| Create / replace / migrate Global Supervisor | — | — | — | — | ✅ |
| View `security_events` audit logs | — | — | — | ✅ | ✅ |

---

## 12. Application Screenshots

All screenshots below were captured from **real Google Chrome** runs against the live FastAPI backend and isolated SQLite database.

<details open>
<summary><b>Global Supervisor, AI Routing & Conflict Resolution</b></summary>

| Global Supervisor Dashboard (10 Tabs) | AI Automatic Assignment (Demo 1) |
|---|---|
| ![Global Supervisor Dashboard](Runtime_Terrors/03_Demo/Screenshots/06_Global_Supervisor_Dashboard.png) | ![AI Automatic Assignment](Runtime_Terrors/03_Demo/Screenshots/04_AI_Automatic_Assignment.png) |

| Duty Officer Reports Incorrect Assignment (Demo 3) | Global Assignment History Timeline |
|---|---|
| ![Department Conflict](Runtime_Terrors/03_Demo/Screenshots/08_Department_Conflict.png) | ![Assignment History](Runtime_Terrors/03_Demo/Screenshots/20_Grievance_Assignment_Timeline.png) |

| Admin Global Supervisor Form (Dept Hidden) | Duplicate Active Supervisor Blocked (`409`) |
|---|---|
| ![Admin Global Supervisor Create](Runtime_Terrors/03_Demo/Screenshots/01_Admin_Global_Supervisor_Create.png) | ![Duplicate Blocked](Runtime_Terrors/03_Demo/Screenshots/15_Duplicate_Global_Supervisor_Blocked.png) |

</details>

<details>
<summary><b>Extensions E1–E5 & Responsive Mobile View</b></summary>

| E1 Live Policy Update | E1 Missing Required Field Prompt |
|---|---|
| ![Live Policy Update](Runtime_Terrors/03_Demo/Screenshots/09_Live_Policy_Update.png) | ![Missing Field Prompt](Runtime_Terrors/03_Demo/Screenshots/10_Schema_Missing_Field_Prompt.png) |

| E2 Security Audit Events | E3 Hand-off Loop Detection Modal |
|---|---|
| ![Security Events](Runtime_Terrors/03_Demo/Screenshots/21_Admin_Security_Audit_Events.png) | ![Hand-off Loop](Runtime_Terrors/03_Demo/Screenshots/13_Handoff_Loop_Detection.png) |

| E4 Image Verification (Attempt 1/5) | E5 Offline Submission Queue |
|---|---|
| ![Image Verification](Runtime_Terrors/03_Demo/Screenshots/14_Image_Verification.png) | ![Offline Submission](Runtime_Terrors/03_Demo/Screenshots/16_Offline_Submission.png) |

| Department Workload | Mobile Responsive (`390×844`) |
|---|---|
| ![Department Workload](Runtime_Terrors/03_Demo/Screenshots/18_Department_Workload.png) | ![Mobile Responsive](Runtime_Terrors/03_Demo/Screenshots/23_Mobile_Responsive_390x844.png) |

</details>

*(Note: Dedicated screenshots for Langfuse dashboard, E6 hotspots, and E7 standalone escalation screen are not checked into the repo — never fabricated.)*

---

## 13. Project Folder Structure

```text
.
├── backend/                     # Live Render deployment backend (app/, alembic/ 0001→0008, tests/)
├── frontend/                    # Live static SPA frontend (index.html, css/, js/, sw.js)
├── data/                        # CSV seed datasets & policy reference files
├── reports/                     # Detailed E1–E7, Global Supervisor & UI test reports
├── render.yaml                  # Render web service configuration
├── run.py                       # Root local launcher (backend + frontend)
└── Runtime_Terrors/             # Official HackFusion 4.0 submission package
    ├── 01_Source_Code/          # Clean standalone Frontend/, Backend/, Database/, Other_Files/
    ├── 02_Documentation/        # README.md, Project_Overview.pdf, Architecture_Diagram.png
    ├── 03_Demo/                 # Demo_Guide.md, Screenshots/ (23 real Chrome PNGs)
    ├── 04_Test_Cases/           # Test_Cases.pdf, Sample_Test_Data/, Automated_Tests/, Test_Reports/, Logs/
    ├── 05_Presentation/         # Project_Presentation.pptx (20 editable slides)
    └── 06_Setup_Instructions/   # Installation_Guide.md, Requirements.txt, Environment_Configuration.md, .env.example
```

---

## 14. Installation & Local Setup

```powershell
# 1. Clone repository
git clone https://github.com/ankushmanekar1105-ops/runtime-terrors.git
cd "runtime-terrors"

# 2. Backend virtualenv & dependencies
cd backend
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Configure environment (copy template and fill placeholders)
cd ..
Copy-Item .env.example .env

# 4. Run PostgreSQL migrations (skip if using local SQLite demo)
cd backend
.\venv\Scripts\python.exe -m alembic upgrade head
cd ..

# 5. Start backend (127.0.0.1:8000) + frontend (127.0.0.1:5500)
python run.py sqlite      # Local SQLite (zero external DB needed)
# OR: python run.py       # Uses DATABASE_URL from .env (PostgreSQL/Neon)

# Optional: Standalone submission package launcher
python Runtime_Terrors/01_Source_Code/Other_Files/run_submission.py
```

- **Frontend:** `http://127.0.0.1:5500`
- **Backend API & Swagger:** `http://127.0.0.1:8000/docs`

---

## 15. Environment Variables

Full guide: [Environment_Configuration.md](Runtime_Terrors/06_Setup_Instructions/Environment_Configuration.md) · Template: [.env.example](Runtime_Terrors/06_Setup_Instructions/.env.example)

| Variable | Purpose | Required | Safe Example |
|---|---|---|---|
| `DATABASE_URL` | PostgreSQL (Neon) or SQLite connection URI | Yes | `postgresql+psycopg://USER:PASS@HOST/neondb?sslmode=require` |
| `DATA_DIR` | Seed CSV directory | Yes | `../data` (`../Database/seeds` in submission copy) |
| `JWT_SECRET_KEY` | Bearer JWT signing secret | Yes | `<48-byte-random-secret>` |
| `AUTH_PEPPER` | Server-side bcrypt pepper | Yes | `<random-pepper>` |
| `GEMINI_API_KEY` | Gemini intake, voice & optional vision | Optional | `PASTE_YOUR_GEMINI_API_KEY_HERE` |
| `GEMINI_MODEL` | Gemini model ID | Optional | `gemini-3.5-flash-lite` |
| `GROQ_API_KEY` | Optional backup speech-to-text | Optional | `your_groq_api_key_here` |
| `LANGFUSE_PUBLIC_KEY` | Langfuse project public key | Optional | `pk-lf-...` |
| `LANGFUSE_SECRET_KEY` | Langfuse project secret key | Optional | `sk-lf-...` |
| `LANGFUSE_HOST` | Langfuse host URL | Optional | `https://cloud.langfuse.com` |
| `AWS_ENDPOINT_URL_S3` / `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_REGION` / `STORAGE_BUCKET` | Persistent S3-compatible storage (Neon Object Storage) | Prod | `https://<branch>.storage...` |
| `CONFLICT_CONFIDENCE_THRESHOLD` | Routing confidence cutoff to Global Supervisor | Optional | `0.60` |
| `EVIDENCE_ENABLE_AI` | Enable Gemini Vision in E4 verification | Optional | `true` (`false` for deterministic benchmark) |
| `HF_DEMO_RESET` | Enable Policy Admin reset to V1 | Optional | `0` |
| `CORS_ORIGINS` | Allowed frontend origins | Optional | `*` |

---

## 16. Testing & Quality Assurance

> **Honest reporting:** Only executed tests are counted as passed below.

| Module / Suite | Total | Passed | Failed | Blocked | Pass Rate |
|---|---:|---:|---:|---:|---:|
| E1 — Live Policy & Schema (`test_policy_lifecycle.py` + matrix) | 4 | 4 | 0 | 0 | **100.0%** |
| E1 — Individual Grievance Override (`test_e1_individual_grievance_override.py`, `E1-G01`–`G28`) | 1 bundle | 1 | 0 | 0 | **100.0%** |
| E2 — Security & Injection (`test_ext02_*`) | 17 | 17 | 0 | 0 | **100.0%** |
| E3 — Multi-Dept Tasks & Loops (`test_ext03_tasks.py` + matrix) | 5 | 5 | 0 | 0 | **100.0%** |
| E4 — Evidence Verification & 5-Attempt Cap | 9 | 9 | 0 | 0 | **100.0%** |
| E4 — 19-Pair Labeled CV Benchmark (AI disabled) | 19 | 18 exact | 1 FP | 0 | **94.74%** |
| E5 — Offline & Silent Citizens (`test_ext05_connectivity.py`) | 5 | 5 | 0 | 0 | **100.0%** |
| E6 — Recurring Hotspots Smoke (`test_ext06_hotspots.py`) | 4 | 4 | 0 | 0 | **100.0%** |
| E7 — Reopening & Escalation Smoke (`test_ext07_reopen_escalation.py`) | 3 | 3 | 0 | 0 | **100.0%** |
| Global Supervisor (`test_global_supervisor_sup_t01_t50.py`) | 3 bundles | 3 | 0 | 0 | **100.0%** |
| API Contract & S3 Storage (`test_api_contract.py`) | 8 | 8 | 0 | 0 | **100.0%** |
| **Combined Backend `pytest` Total** | **59** | **59** | **0** | **0** | **100.0%** |
| Real Chrome Playwright — E1–E5 UI (`run_ui_e1_to_e5.py`) | 6 (×2 runs) | 6 (×2) | 0 | 0 | **100.0%** |
| Real Chrome Playwright — E1 Individual Override (`run_ui_e1_individual_override.py`) | 1 | 1 | 0 | 0 | **100.0%** |
| Real Chrome Playwright — Global Supervisor Demos 1–3 | 5 | 5 | 0 | 0 | **100.0%** |

```powershell
# Run full isolated SQLite regression suite
cd backend
$env:DATABASE_URL = "sqlite:///$env:TEMP/hf_verify.db"
$env:GEMINI_API_KEY = ""
.\venv\Scripts\python.exe -m pytest tests/test_global_supervisor_sup_t01_t50.py tests/test_api_contract.py tests/test_policy_lifecycle.py tests/test_ext02_security.py tests/test_ext02_hackfusion_security.py tests/test_ext03_tasks.py tests/test_evidence_verification.py tests/test_ext05_connectivity.py tests/test_ext06_hotspots.py tests/test_ext07_reopen_escalation.py tests/test_e1_to_e5_comprehensive.py -v
```

*(Note: Pre-existing `test_accounts_and_media.py:337` still asserts an older `422` exact-duplicate photo behavior superseded by the E4 5-attempt escalation policy.)*

---

## 17. Security & Reliability

- **Authentication & MFA:** Salted + peppered `bcrypt` password/PIN hashing, `PyJWT` Bearer auth, `session_version` revocation, and Fernet-encrypted TOTP MFA for staff accounts.
- **RBAC Enforcement:** FastAPI role guards (`require_citizen`, `require_officer`, `require_reviewer`, `require_policy_admin`, `require_senior_officer`) operate independently of AI output.
- **DB-Level Integrity:** Partial unique index `uq_single_active_global_supervisor`, `Idempotency-Key` uniqueness, optimistic `expected_rev` concurrency guard, and SQLite WAL mode (`busy_timeout=30000`).
- **Prompt Injection & PII Safety:** Untrusted boundary framing, `mask_pii()`, recursive Langfuse scrubbing, and append-only `security_events`, `audit_logs`, and `assignment_history`.
- **Safe Recovery:** Durable `PENDING_ADMIN_NO_SUPERVISOR` fallback queue ensures no complaint is ever lost if no active Global Supervisor exists.

---

## 18. Innovation & Highlights

- **Single Global Supervisor + Smart Auto-Routing:** Keeps clean tickets flowing straight to Duty Officers while centralizing every ambiguous or disputed case with zero duplicate supervisors.
- **Zero-Restart Live Policy Engine:** Runtime policy & schema updates migrate open cases cleanly without losing IDs, deadlines, or history.
- **5-Attempt E4 Anti-Spoofing Escalation:** Deterministic computer vision catches duplicates/crops/rotations/unrelated scenes and automatically blocks offending officers from re-handling the ticket.
- **Offline-First PWA:** Citizens in low-network areas can draft, queue, and auto-retry with strict idempotency.
- **Privacy-First Observability:** Langfuse tracing across 7 core stages with PII scrubbed before emission.

---

## 19. Limitations & Future Scope

**Current Known Limitations**
- Live AI classification, translation, voice transcription, and Vision enrichment require `GEMINI_API_KEY` (graceful deterministic fallbacks active when offline).
- `mask_pii()` regex can slightly over-redact certain English phrases (e.g., `"unsure which"` → `[NAME_REDACTED]`).
- E6 & E7 are verified via backend smoke tests; dedicated Playwright screenshot flows are planned next.
- An unrelated 33.8 MB file (`data/docs/2026-52/Eggbound (3).html`) remains tracked at repo root (excluded from `Runtime_Terrors/`).

**Future Scope**
- Additional regional languages, SMS/WhatsApp webhook notifications, GIS hotspot map overlays, real-world field photo threshold tuning, and expanded E6/E7 browser UI automation.

---

## 20. Team & Hackathon Details

- **Team Name:** Runtime Terrors (`Runtime_Terrors`)
- **Hackathon:** HackFusion 4.0 — AI-Powered Grievance Redressal System
- **GitHub Repository:** [ankushmanekar1105-ops/runtime-terrors](https://github.com/ankushmanekar1105-ops/runtime-terrors)
- **Verified Git Contributors:** `@ankushmanekar1105-ops`, `@atharvasdev`, `@atharvmeshram156` *(individual member names/roles intentionally left unguessed)*

---

## 21. Documentation & Quick Links

| Resource | Link |
|---|---|
| 🌐 Live Frontend | [LIVE_FRONTEND_URL](LIVE_FRONTEND_URL) |
| ⚙️ Backend API (Render) | [https://hackfusion04.onrender.com](https://hackfusion04.onrender.com) |
| 📖 Swagger API Docs | [https://hackfusion04.onrender.com/docs](https://hackfusion04.onrender.com/docs) |
| 📊 Langfuse Observability | [LANGFUSE_PUBLIC_URL](LANGFUSE_PUBLIC_URL) *(restricted)* |
| 📘 Project Overview PDF | [Project_Overview.pdf](Runtime_Terrors/02_Documentation/Project_Overview.pdf) |
| 🏗️ Architecture Diagram | [Architecture_Diagram.png](Runtime_Terrors/02_Documentation/Architecture_Diagram.png) |
| 🎬 Demo Guide & Screenshots | [Demo_Guide.md](Runtime_Terrors/03_Demo/Demo_Guide.md) · [Screenshots](Runtime_Terrors/03_Demo/Screenshots/) |
| 🧪 Test Cases PDF & Reports | [Test_Cases.pdf](Runtime_Terrors/04_Test_Cases/Test_Cases.pdf) · [UI-Test-Report.html](reports/UI-Test-Report.html) · [Supervisor-UI-Test-Report.html](reports/Supervisor-UI-Test-Report.html) |
| 🗂️ Sample Test Data | [Sample_Test_Data/](Runtime_Terrors/04_Test_Cases/Sample_Test_Data/) |
| 📑 Presentation (20 Slides) | [Project_Presentation.pptx](Runtime_Terrors/05_Presentation/Project_Presentation.pptx) |
| 🛠️ Setup Instructions | [Installation_Guide.md](Runtime_Terrors/06_Setup_Instructions/Installation_Guide.md) · [Environment_Configuration.md](Runtime_Terrors/06_Setup_Instructions/Environment_Configuration.md) · [Requirements.txt](Runtime_Terrors/06_Setup_Instructions/Requirements.txt) |
| 📦 Restructuring Report | [RESTRUCTURING_REPORT.md](reports/RESTRUCTURING_REPORT.md) |
