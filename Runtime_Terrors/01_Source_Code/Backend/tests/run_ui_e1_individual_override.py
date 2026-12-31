"""Real Google Chrome Playwright Verification for E1 Individual Grievance Rescheduling
Critical Isolation Test: GRV-0001 -> 7d, GRV-0002 -> 5d, GRV-0003 -> 5d, new GRV-0004 -> 5d.
Captures genuine before/after screenshots under reports/UI-Screenshots/.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[2]
BE = REPO / "backend"
FE = REPO / "frontend"
SHOTS = REPO / "reports/UI-Screenshots"
LOGS = REPO / "reports/logs"
SHOTS.mkdir(parents=True, exist_ok=True)
LOGS.mkdir(parents=True, exist_ok=True)


def wait_port(host: str, port: int, timeout: float = 40.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            with socket.create_connection((host, port), timeout=1.0):
                return
        except OSError:
            time.sleep(0.25)
    raise RuntimeError(f"Timeout {host}:{port}")


def submit_pothole(api_base: str, tok: str, summary: str) -> str:
    req = urllib.request.Request(
        f"{api_base}/api/grievances/submit",
        data=json.dumps({
            "raw_text": f"Pothole: {summary}",
            "masked_text": f"Pothole: {summary}",
            "category_id": "C001",
            "department": "Public Works Department",
            "taluka": "Nanded",
            "locality": "Urban: Shivaji Chowk",
            "summary": summary,
            "priority": "MEDIUM",
            "estimated_sla_hours": 120,
            "confidence": 0.93,
            "draft_source": "gemini",
        }).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}", "Idempotency-Key": str(uuid.uuid4())},
    )
    return json.loads(urllib.request.urlopen(req).read().decode())["grievance_id"]


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="hf_e1g_ui_"))
    db_file = tmp / "e1g.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = "sqlite:///" + db_file.as_posix()
    env["JWT_SECRET_KEY"] = "e1g-ui-jwt-secret-1234567890123456789"
    env["AUTH_PEPPER"] = "e1g-ui-pepper-1234567890123456789"
    env["GEMINI_API_KEY"] = ""

    seed_code = (
        "from app.database import init_db_and_load_csvs, SessionLocal, User\n"
        "from app.security import generate_salt, hash_secret\n"
        "init_db_and_load_csvs()\n"
        "db=SessionLocal()\n"
        "def add(r,n,e=None,m=None,p='StrongPass!123',d=None):\n"
        " s=generate_salt()\n"
        " db.add(User(role=r,name=n,email=e,mobile_number=m,district='Nanded',department_id=d,taluka='Nanded',salt=s,password_hash=hash_secret(p,s),is_active=True,is_verified=True,mfa_enabled=False,session_version=1))\n"
        "add('POLICY_ADMIN','Admin E1','admin.e1@test.gov',p='AdminPass!123')\n"
        "add('DUTY_OFFICER','PWD Officer','pwd.e1@test.gov',p='DutyPass!123',d='D001')\n"
        "add('CITIZEN','Cit E1',m='9444444401',p='1234')\n"
        "db.commit(); db.close(); print('SEED_OK')\n"
    )
    subprocess.check_call([sys.executable, "-c", seed_code], cwd=str(BE), env=env)
    be_log = open(LOGS / "e1g_ui_backend.log", "w", encoding="utf-8")
    p_be = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"], cwd=str(BE), env=env, stdout=be_log, stderr=be_log)
    p_fe = subprocess.Popen([sys.executable, "-m", "http.server", "5500", "--bind", "127.0.0.1"], cwd=str(FE), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_port("127.0.0.1", 8000)
        wait_port("127.0.0.1", 5500)
        api_base = "http://127.0.0.1:8000"
        cit_tok = json.loads(urllib.request.urlopen(urllib.request.Request(
            f"{api_base}/api/auth/login",
            data=json.dumps({"role": "CITIZEN", "identifier": "9444444401", "secret": "1234"}).encode(),
            headers={"Content-Type": "application/json"},
        )).read().decode())["access_token"]
        adm_tok = json.loads(urllib.request.urlopen(urllib.request.Request(
            f"{api_base}/api/auth/login",
            data=json.dumps({"identifier": "admin.e1@test.gov", "secret": "AdminPass!123"}).encode(),
            headers={"Content-Type": "application/json"},
        )).read().decode())["access_token"]

        g1 = submit_pothole(api_base, cit_tok, "GRV-101 Pothole Nanded")
        g2 = submit_pothole(api_base, cit_tok, "GRV-102 Pothole Nanded")
        g3 = submit_pothole(api_base, cit_tok, "GRV-103 Pothole Nanded")

        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1366, "height": 900})
            page.goto("http://127.0.0.1:5500/", wait_until="domcontentloaded")
            page.click('button[data-role="OFFICER"]')
            page.select_option("#officerRole", "admin")
            page.fill('input[name="identifier"]', "admin.e1@test.gov")
            page.fill('input[name="secret"]', "AdminPass!123")
            page.click('form#auth button:has-text("Sign in")')
            page.wait_for_selector("#lpGrievanceId", timeout=15000)

            # 1. Fetch g1 -> verify read-only auto-filled category/taluka & BEFORE screenshot
            page.fill("#lpGrievanceId", g1)
            page.click("#lpFetchBtn")
            page.wait_for_selector("#lpGrievanceCard:not([hidden])", timeout=10000)
            assert page.locator("#lpCategoryId").get_attribute("readonly") is not None
            assert page.locator("#lpTaluka").get_attribute("readonly") is not None
            page.locator("#pa-live-patch").scroll_into_view_if_needed()
            page.screenshot(path=str(SHOTS / "e1g_01_before_reschedule.png"))

            # 2. Change SLA to 7 days -> Preview -> Confirm modal screenshot -> Apply!
            page.fill("#lpSlaDays", "7")
            page.fill("#lpReason", "Additional repair work required")
            page.click("#lpPreviewBtn")
            page.wait_for_selector("#lpConfirmCard", timeout=10000)
            page.locator("#lpConfirmCard").scroll_into_view_if_needed()
            page.screenshot(path=str(SHOTS / "e1g_02_confirmation_preview.png"))

            page.click("#lpConfirmApplyBtn")
            page.wait_for_selector("#pa-live-patch-result .ok", timeout=10000)
            page.locator("#pa-live-patch").scroll_into_view_if_needed()
            page.screenshot(path=str(SHOTS / "e1g_03_after_reschedule.png"))

            # 3. Verify Clear Selection works
            page.click("#lpClearBtn")
            assert page.locator("#lpCategoryId").get_attribute("readonly") is None
            assert page.locator("#lpGrievanceId").input_value() == ""
            browser.close()

        # 4. Submit new g4 & verify EXACT isolation (7d, 5d, 5d, 5d!)
        g4 = submit_pothole(api_base, cit_tok, "GRV-104 New Pothole")
        def get_days(gid: str) -> int:
            r = urllib.request.Request(f"{api_base}/api/admin/grievances/{gid}/summary", headers={"Authorization": f"Bearer {adm_tok}"})
            return json.loads(urllib.request.urlopen(r).read().decode())["current_sla_days"]
        d1, d2, d3, d4 = get_days(g1), get_days(g2), get_days(g3), get_days(g4)
        print(f"ISOLATION_CHECK: {g1}={d1}d, {g2}={d2}d, {g3}={d3}d, {g4}={d4}d")
        assert (d1, d2, d3, d4) == (7, 5, 5, 5), f"Isolation failed: {(d1, d2, d3, d4)}"
        print("E1_INDIVIDUAL_UI_DEMO_PASS")
        return 0
    finally:
        for proc in (p_be, p_fe):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        be_log.close()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
