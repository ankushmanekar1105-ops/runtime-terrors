# Installation & Setup Guide

## Prerequisites
- Python **3.12+** (tested on Python `3.14.2`)
- Google Chrome (for Playwright UI testing)
- Node.js **18+** *(optional — only needed for `node --check` or Neon CLI)*
- PostgreSQL (Neon Lakebase recommended for production; SQLite works locally out-of-the-box)

## 1. Backend Setup
```powershell
cd Runtime_Terrors/01_Source_Code/Backend
python -m venv venv
.env\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 2. Environment Configuration
Copy `06_Setup_Instructions/.env.example` to `Backend/.env` and replace placeholder secrets (`JWT_SECRET_KEY`, `AUTH_PEPPER`, `GEMINI_API_KEY`, `DATABASE_URL`). Never commit real `.env` files.

## 3. Database Initialization & Migrations
```powershell
cd Runtime_Terrors/01_Source_Code/Backend
# For PostgreSQL:
python -m alembic upgrade head
# Seed CSVs automatically run on startup (idempotent).
# Set DATA_DIR=../Database/seeds when launching from 01_Source_Code/Backend.
```

## 4. Start Application (Local SQLite Demo)
```powershell
cd Runtime_Terrors
python 01_Source_Code/Other_Files/run_submission.py
```
- Backend API & Swagger docs: `http://127.0.0.1:8000/docs`
- Frontend Portal: `http://127.0.0.1:5500`

## 5. Run Automated Tests (Isolated SQLite)
```powershell
cd Runtime_Terrors/01_Source_Code/Backend
$env:DATABASE_URL = "sqlite:///$env:TEMP/hf_verify.db"
$env:GEMINI_API_KEY = ""
$env:DATA_DIR = "../Database/seeds"
.env\Scripts\python.exe -m pytest tests/test_global_supervisor_sup_t01_t50.py tests/test_api_contract.py tests/test_policy_lifecycle.py tests/test_ext02_security.py tests/test_ext02_hackfusion_security.py tests/test_ext03_tasks.py tests/test_evidence_verification.py tests/test_ext05_connectivity.py tests/test_ext06_hotspots.py tests/test_ext07_reopen_escalation.py tests/test_e1_to_e5_comprehensive.py -v
```
*(Optional Playwright UI)*: `pip install playwright && playwright install ffmpeg`, then run `python tests/run_ui_e1_to_e5.py` and `python tests/run_ui_global_supervisor.py`.

## Troubleshooting
- **Port 8000 busy:** Stop stale uvicorn processes before starting.
- **SQLite locked:** WAL mode and `busy_timeout=30000` are enabled automatically in `database.py`.
- **Service Worker stale cache:** Hard refresh (`Ctrl+Shift+R`); current cache is `sukrut-shell-v26`.
