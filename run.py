"""
Standard Python launcher for Runtime Terrors (HackFusion 4.0).

Usage (from repo root):
    python run.py                 # Start backend + frontend (DATABASE_URL from .env)
    python run.py sqlite          # Start backend (local SQLite) + frontend
    python run.py backend         # Start backend only (DATABASE_URL from .env)
    python run.py backend-sqlite  # Start backend only (local SQLite)
    python run.py frontend        # Start frontend only (http://127.0.0.1:5500)
    python run.py test            # Run pytest suite
"""
import os
import signal
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND_DIR = ROOT / "backend"
FRONTEND_DIR = ROOT / "frontend"
VENV_PYTHON = BACKEND_DIR / "venv" / "Scripts" / "python.exe"
if not VENV_PYTHON.exists():
    VENV_PYTHON = BACKEND_DIR / "venv" / "bin" / "python"
if not VENV_PYTHON.exists():
    VENV_PYTHON = Path(sys.executable)

mode = sys.argv[1].lower() if len(sys.argv) > 1 else "all"
use_sqlite = "sqlite" in mode

if mode == "test":
    raise SystemExit(
        subprocess.call(
            [str(VENV_PYTHON), "-m", "pytest", str(BACKEND_DIR / "tests"), "-v"],
            cwd=str(ROOT),
        )
    )

run_backend = mode in ("all", "dev", "sqlite", "backend", "backend-sqlite")
run_frontend = mode in ("all", "dev", "sqlite", "frontend")

if not (run_backend or run_frontend):
    print(__doc__.strip())
    raise SystemExit(1)

env = os.environ.copy()
if use_sqlite:
    env["DATABASE_URL"] = "sqlite:///./grievance_redressal_v2.db"

procs: list[subprocess.Popen] = []

if run_backend:
    label = "SQLite local" if use_sqlite else "DATABASE_URL from .env"
    print(f"Backend  -> http://127.0.0.1:8000/docs ({label})")
    procs.append(
        subprocess.Popen(
            [str(VENV_PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--timeout-keep-alive", "30"],
            cwd=str(BACKEND_DIR),
            env=env,
        )
    )

if run_frontend:
    print("Frontend -> http://127.0.0.1:5500")
    procs.append(
        subprocess.Popen(
            [sys.executable, "-m", "http.server", "5500", "--bind", "127.0.0.1", "--directory", str(FRONTEND_DIR)],
            cwd=str(ROOT),
        )
    )


def shutdown(*_args):
    for p in procs:
        if p.poll() is None:
            p.terminate()
    for p in procs:
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
    raise SystemExit(0)


signal.signal(signal.SIGINT, shutdown)
signal.signal(signal.SIGTERM, shutdown)

try:
    for p in procs:
        p.wait()
except KeyboardInterrupt:
    shutdown()
