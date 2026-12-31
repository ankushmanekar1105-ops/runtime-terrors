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
  <a href="../04_Test_Cases/Test_Cases.pdf"><img src="https://img.shields.io/badge/📋_Test_Reports-PDF-7c3aed?style=flat-square" alt="Test Reports"></a>
  <a href="../05_Presentation/Project_Presentation.pptx"><img src="https://img.shields.io/badge/📑_Presentation-20_Slides_PPTX-d97706?style=flat-square" alt="Presentation"></a>
</p>

</div>

---

## 📑 Table of Contents

- [1. Project Overview](#-1-project-overview)
- [2. All Seven HackFusion Extensions (E1–E7)](#-2-all-seven-hackfusion-extensions-e1e7)
- [3. Langfuse — AI Observability](#-3-langfuse--ai-observability)
- [4. System Architecture](#-4-system-architecture)
- [5. Live Deployment](#-5-live-deployment)
- [6. Application Screenshots](#-6-application-screenshots)
- [7. Quick Start (Standalone Submission Copy)](#-7-quick-start-standalone-submission-copy)
- [8. Testing & Quality Assurance](#-8-testing--quality-assurance)
- [9. Quick Links](#-9-quick-links)

*(Full extended documentation, problem/solution matrix, role permissions table, Mermaid workflows, and environment variable table also live in repository root [../../README.md](../../README.md).)*

---

## 1. Project Overview

- **AI-powered multilingual intake** (English / Hindi / Marathi, text & voice) with PII masking and translation.
- **Intelligent automatic assignment** directly to the least-loaded active `DUTY_OFFICER` for confident, valid, active complaints.
- **Single active Global Supervisor** (`department_id = None`, DB partial unique index `uq_single_active_global_supervisor`) with a 10-tab cross-department dashboard.
- **Live policy & schema evolution (E1)** with zero server restart preserving original `grievance_id`, timestamp, and history.
- **Multi-department DAG tasks & loop detection (E3)** with mandatory Senior Officer escalation.
- **Deterministic + AI field evidence verification (E4)** with 5-attempt cap and blocked reassignment.
- **Offline-first IndexedDB queue (E5)** with `Idempotency-Key` auto-retry and non-punitive silence handling.
- **Recurring hotspots (E6)** and **reopening/escalation ladder (E7)**.
- **Privacy-first Langfuse observability** across 7 instrumented AI & workflow stages (`capture_input=False, capture_output=False`, recursive `mask_pii()`).

---

## 2. All Seven HackFusion Extensions (E1–E7)

| Extension | Feature | Implementation | UI Tested (Chrome) | Status |
|---|---|---|---|---|
| **E1** | Live Policy, Schema & Individual Grievance Override (`V1→V4` + `live-patch` + `GRIEVANCE` scope) | `01_Source_Code/Backend/app/extensions/policy.py` | ✅ `UI-E1` (×2) + `UI-E1G` | **PASS** |
| **E2** | Adversarial Inputs & Prompt Injection | `01_Source_Code/Backend/app/security_guard.py` | ✅ `UI-E2` (×2 runs) | **PASS** |
| **E3** | Department Dependencies & Hand-off Loops | `01_Source_Code/Backend/app/task_service.py` | ✅ `UI-E3` (×2 runs) | **PASS** |
| **E4** | Field Verification, Anti-Spoofing & 5-Attempt Cap | `01_Source_Code/Backend/app/evidence_verifier.py` | ✅ `UI-E4` (×2 runs) | **PASS** |
| **E5** | Silent Citizens & Poor Connectivity | `01_Source_Code/Backend/app/connectivity_service.py` | ✅ `UI-E5` (×2 runs) | **PASS** |
| **E6** | Recurring Hotspots & Possible Root Causes | `01_Source_Code/Backend/app/hotspot_service.py` | ⏳ Smoke test only (`4/4` backend) | **PASS (Smoke)** |
| **E7** | Reopening & Escalating Missed Deadlines | `01_Source_Code/Backend/app/connectivity_service.py` | ⏳ Smoke test only (`3/3` backend) | **PASS (Smoke)** |
| **Global Sup** | Single Global Supervisor & Intelligent Routing | `routing_service.py`, `main.py`, `officers.js` | ✅ `GS-UI-01/02`, `DEMO-1–3` | **PASS** |

---

## 3. Langfuse — AI Observability

- **Instrumented Spans (`@_safe_observe`):** `01_Conversational_Intake_Agent`, `02_Case_Memory_RAG_Agent`, `03_Duplicate_Clustering_Agent`, `04_Policy_And_Safety_Gatekeeper`, `05_Autonomous_Action_Dispatcher`, `04_Field_Evidence_Verification`, `06_Recurring_Hotspot_Analysis`.
- **Privacy:** `capture_input=False, capture_output=False`, recursive `mask_pii()` scrubbing, graceful no-op when unconfigured, `flush()`/`shutdown()` on lifespan teardown.
- **Dashboard:** [LANGFUSE_PUBLIC_URL](LANGFUSE_PUBLIC_URL) *(restricted access until public share link configured)*.

---

## 4. System Architecture

![Sukrut System Architecture](Architecture_Diagram.png)

---

## 5. Live Deployment

| Service | Platform | Live URL | Status |
|---|---|---|---|
| **Frontend** | Static SPA | [LIVE_FRONTEND_URL](LIVE_FRONTEND_URL) | Placeholder — replace URL |
| **Backend API** | Render | [https://hackfusion04.onrender.com](https://hackfusion04.onrender.com) | Configured in `config.js` |
| **API Docs** | Render (Swagger) | [https://hackfusion04.onrender.com/docs](https://hackfusion04.onrender.com/docs) | Derived from live backend |
| **AI Observability** | Langfuse Cloud | [LANGFUSE_PUBLIC_URL](LANGFUSE_PUBLIC_URL) | Restricted access |
| **Database** | PostgreSQL (Neon) | *Private* | Not publicly exposed |

---

## 6. Application Screenshots

| Global Supervisor Dashboard | AI Automatic Assignment |
|---|---|
| ![Global Supervisor Dashboard](../03_Demo/Screenshots/06_Global_Supervisor_Dashboard.png) | ![AI Automatic Assignment](../03_Demo/Screenshots/04_AI_Automatic_Assignment.png) |

| E1 Live Policy Update | E3 Hand-off Loop Detection |
|---|---|
| ![Live Policy Update](../03_Demo/Screenshots/09_Live_Policy_Update.png) | ![Hand-off Loop](../03_Demo/Screenshots/13_Handoff_Loop_Detection.png) |

| E4 Image Verification | E5 Offline Submission |
|---|---|
| ![Image Verification](../03_Demo/Screenshots/14_Image_Verification.png) | ![Offline Submission](../03_Demo/Screenshots/16_Offline_Submission.png) |

See all 23 screenshots in [../03_Demo/Screenshots/](../03_Demo/Screenshots/).

---

## 7. Quick Start (Standalone Submission Copy)

```powershell
cd Runtime_Terrors
python 01_Source_Code/Other_Files/run_submission.py
```

- Frontend: `http://127.0.0.1:5500`
- Backend API & Swagger: `http://127.0.0.1:8000/docs`

Full instructions: [../06_Setup_Instructions/Installation_Guide.md](../06_Setup_Instructions/Installation_Guide.md) · Env vars: [../06_Setup_Instructions/Environment_Configuration.md](../06_Setup_Instructions/Environment_Configuration.md) · Requirements: [../06_Setup_Instructions/Requirements.txt](../06_Setup_Instructions/Requirements.txt)

---

## 8. Testing & Quality Assurance

- **Backend `pytest` (isolated SQLite):** **59 / 59 PASS (100.0%)** (`52` E1–E5 incl. Individual Override + Global Supervisor + API Contracts + `7` E6/E7 smoke).
- **Real Chrome Playwright UI:** **6/6 E1–E5 (×2 runs) + 1/1 E1 Individual Override + 5/5 Global Supervisor Demos 1–3 = 12/12 PASS**.
- **E4 Deterministic Image Benchmark (19 pairs, AI disabled):** **18/19 exact verdict match** (`94.74%` accuracy, `92.31%` precision, `100.0%` recall).

---

## 9. Quick Links

- [Project_Overview.pdf](Project_Overview.pdf)
- [Architecture_Diagram.png](Architecture_Diagram.png)
- [Demo_Guide.md](../03_Demo/Demo_Guide.md)
- [Test_Cases.pdf](../04_Test_Cases/Test_Cases.pdf)
- [Sample_Test_Data/](../04_Test_Cases/Sample_Test_Data/)
- [Test_Reports/](../04_Test_Cases/Test_Reports/)
- [Project_Presentation.pptx](../05_Presentation/Project_Presentation.pptx)
- [Installation_Guide.md](../06_Setup_Instructions/Installation_Guide.md)
- [Environment_Configuration.md](../06_Setup_Instructions/Environment_Configuration.md)
- [Requirements.txt](../06_Setup_Instructions/Requirements.txt)
- [Sanitized .env.example](../06_Setup_Instructions/.env.example)
