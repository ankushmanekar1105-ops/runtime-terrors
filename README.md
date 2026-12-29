# Runtime Terrors — Grievance Redressal (HackFusion 4.0)

Clean starter repository extracted from `hackfusion4-agentic-redressal-secured`.
See [ARCHITECTURE.md](ARCHITECTURE.md) for the complete system design, extracted backend blueprints, and all 7 Extension requirements.

## Important Note on `backend/app/*.py`
The files inside `backend/app/` (`database.py`, `security.py`, `rag_store.py`, `agents.py`, `schemas.py`, `webhooks.py`, `main.py`) are **concise extracted blueprints** containing the schemas, function signatures, and core design notes — ready for clean implementation in this new repository.

## Quick Commands (from repo root)
```powershell
python run.py frontend        # Serves the copied frontend at http://127.0.0.1:5500
python run.py backend         # Runs backend (once app modules are implemented)
python run.py backend-sqlite  # Runs backend with local SQLite
python run.py                 # Runs both backend + frontend
python run.py test            # Runs pytest under backend/tests/
```

> **Note about copied `venv/`:** On Windows, copied virtualenvs may contain hardcoded paths in `Scripts/*.exe` wrappers. Always invoke `backend\venv\Scripts\python.exe -m ...`, or recreate cleanly with `python -m venv backend\venv && backend\venv\Scripts\python.exe -m pip install -r backend\requirements.txt`.
