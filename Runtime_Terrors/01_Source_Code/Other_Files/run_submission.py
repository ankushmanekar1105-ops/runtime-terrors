"""Standalone launcher for Runtime_Terrors/01_Source_Code/ (SQLite local demo)."""
import os, signal, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent
BE = SRC / "Backend"
FE = SRC / "Frontend"
SEEDS = SRC / "Database" / "seeds"

env = os.environ.copy()
env.setdefault("DATABASE_URL", f"sqlite:///{(SRC / 'Database' / 'demo_local.db').as_posix()}")
env["DATA_DIR"] = str(SEEDS)

p_be = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"], cwd=str(BE), env=env)
p_fe = subprocess.Popen([sys.executable, "-m", "http.server", "5500", "--bind", "127.0.0.1", "--directory", str(FE)], cwd=str(SRC))
print("Backend  -> http://127.0.0.1:8000/docs")
print("Frontend -> http://127.0.0.1:5500")

def stop(*_):
    for p in (p_be, p_fe):
        if p.poll() is None:
            p.terminate()
    raise SystemExit(0)

signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
for p in (p_be, p_fe):
    p.wait()
