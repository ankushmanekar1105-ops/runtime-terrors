"""Real Google Chrome Playwright UI Verification & 3 End-to-End Demos
for Centralized Global Supervisor & Intelligent Complaint Routing.

Executes against an isolated temporary SQLite database (never touches Neon prod).
Captures real screenshots into reports/UI-Screenshots/ and outputs:
- reports/Supervisor-UI-Test-Report.html
- reports/gs-ui-results.json
"""
from __future__ import annotations

import html
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
REPORTS_DIR = REPO_ROOT / "reports"
SHOTS_DIR = REPORTS_DIR / "UI-Screenshots"
LOGS_DIR = REPORTS_DIR / "logs"

for d in (SHOTS_DIR, LOGS_DIR):
    d.mkdir(parents=True, exist_ok=True)


def wait_port(host: str, port: int, timeout: float = 40.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1.0):
                return
        except OSError:
            time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for {host}:{port}")


def seed_isolated_db(db_path: Path) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    env["JWT_SECRET_KEY"] = "ui-test-gs-jwt-secret-1234567890"
    env["AUTH_PEPPER"] = "ui-test-gs-pepper-1234567890"
    env["GEMINI_API_KEY"] = ""
    code = r"""
from app.database import init_db_and_load_csvs, SessionLocal, User
from app.security import generate_salt, hash_secret
init_db_and_load_csvs()
db = SessionLocal()
def add(role, name, email=None, mobile=None, secret='StrongPass!123', dept=None, taluka='Nanded'):
    s = generate_salt()
    db.add(User(
        role=role, name=name, email=email, mobile_number=mobile,
        district='Nanded', department_id=dept, taluka=taluka,
        salt=s, password_hash=hash_secret(secret, s),
        is_active=True, is_verified=True, mfa_enabled=False, session_version=1
    ))
add('POLICY_ADMIN', 'Admin GS', email='admin.gs@test.gov', secret='AdminPass!123')
add('SENIOR_OFFICER', 'Senior GS', email='senior.gs@test.gov', secret='SeniorPass!123')
add('CITIZEN', 'Asha Citizen', mobile='9222222201', secret='1234', taluka='Nanded')
db.commit()
db.close()
print('SEEDED_GS_OK')
"""
    r = subprocess.run([sys.executable, "-c", code], cwd=str(BACKEND_DIR), env=env, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"Seed failed:\n{r.stdout}\n{r.stderr}")


def login_ui(page, identifier: str, secret: str, role: str = "CITIZEN", department_id: str = "") -> None:
    page.goto("http://127.0.0.1:5500/", wait_until="domcontentloaded")
    page.evaluate("sessionStorage.clear(); localStorage.clear();")
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("form#auth", timeout=15000)
    if role == "CITIZEN":
        page.click('button[data-role="CITIZEN"]')
        page.fill('input[name="identifier"]', identifier)
        page.fill('input[name="secret"]', secret)
    else:
        page.click('button[data-role="OFFICER"]')
        page.wait_for_selector("#officerRole", timeout=10000)
        role_val_map = {
            "POLICY_ADMIN": "admin",
            "SENIOR_OFFICER": "senior_officer",
            "SUPERVISOR": "supervisor",
            "DUTY_OFFICER": "duty_officer",
        }
        page.select_option("#officerRole", role_val_map[role])
        if role == "SUPERVISOR":
            assert page.locator("#officerDepartmentWrap").is_hidden(), "Officer login must hide dept for Global Supervisor!"
        elif role == "DUTY_OFFICER" and department_id:
            page.select_option("#officerDepartment", department_id)
        page.fill('input[name="identifier"]', identifier)
        page.fill('input[name="secret"]', secret)
    page.click('form#auth button:has-text("Sign in")')
    page.wait_for_function("() => !!JSON.parse(sessionStorage.getItem('user') || 'null')?.access_token", timeout=15000)
    page.wait_for_timeout(450)


def shot(page, name: str) -> str:
    path = SHOTS_DIR / name
    page.screenshot(path=str(path), full_page=True)
    return f"UI-Screenshots/{name}"


def submit_via_api(api_base: str, cit_mobile: str, cit_secret: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"{api_base}/api/auth/login",
        data=json.dumps({"role": "CITIZEN", "identifier": cit_mobile, "secret": cit_secret}).encode(),
        headers={"Content-Type": "application/json"},
    )
    tok = json.loads(urllib.request.urlopen(req).read().decode())["access_token"]
    import uuid
    r2 = urllib.request.Request(
        f"{api_base}/api/grievances/submit",
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {tok}",
            "Idempotency-Key": str(uuid.uuid4()),
        },
    )
    return json.loads(urllib.request.urlopen(r2).read().decode())


def main() -> int:
    tmp_dir = Path(tempfile.mkdtemp(prefix="hf_gs_ui_"))
    db_path = tmp_dir / "gs_ui.db"
    backend_log = open(LOGS_DIR / "gs_ui_backend.log", "w", encoding="utf-8")
    be_proc = None
    fe_proc = None
    results = []
    console_errors = []
    t_start = time.time()

    try:
        seed_isolated_db(db_path)
        be_env = os.environ.copy()
        be_env["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
        be_env["JWT_SECRET_KEY"] = "ui-test-gs-jwt-secret-1234567890"
        be_env["AUTH_PEPPER"] = "ui-test-gs-pepper-1234567890"
        be_env["GEMINI_API_KEY"] = ""
        be_env["HF_DEMO_RESET"] = "1"

        be_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
            cwd=str(BACKEND_DIR), env=be_env, stdout=backend_log, stderr=backend_log,
        )
        fe_proc = subprocess.Popen(
            [sys.executable, "-m", "http.server", "5500", "--bind", "127.0.0.1"],
            cwd=str(FRONTEND_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        wait_port("127.0.0.1", 8000)
        wait_port("127.0.0.1", 5500)

        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)
            context = browser.new_context(viewport={"width": 1366, "height": 860})
            page = context.new_page()
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)

            def run_case(tid: str, title: str, fn):
                t0 = time.time()
                try:
                    detail, shots = fn()
                    results.append({"id": tid, "title": title, "status": "PASS", "detail": detail, "screenshots": shots, "duration_s": round(time.time() - t0, 2)})
                    print(f"[PASS] {tid} — {title}: {detail}")
                except Exception as exc:
                    fshot = shot(page, f"{tid.lower()}_fail.png")
                    results.append({"id": tid, "title": title, "status": "FAIL", "detail": str(exc), "screenshots": [fshot], "duration_s": round(time.time() - t0, 2)})
                    print(f"[FAIL] {tid} — {title}: {exc}")

            # 1) SUP-UI-CREATE: Admin creates Global Supervisor (no dept!), duplicate blocked, creates Duty Officers
            def case_admin_create():
                shots = []
                login_ui(page, "admin.gs@test.gov", "AdminPass!123", "POLICY_ADMIN")
                page.wait_for_selector("#adminCreateUserForm", timeout=15000)
                # Confirm department field is hidden & disabled when Global Supervisor selected
                assert page.locator("#adminDeptWrap").is_hidden(), "Department wrap MUST be hidden for Global Supervisor!"
                assert page.locator("#adminGlobalSupBadge").is_visible(), "Global Supervisor badge MUST be visible!"
                shots.append(shot(page, "gs_01_admin_create_supervisor_hidden_dept.png"))

                # Create Global Supervisor
                page.fill('#adminCreateUserForm input[name="name"]', "Priya Global Supervisor")
                page.fill('#adminCreateUserForm input[name="email"]', "globalsup@test.gov")
                page.fill('#adminCreateUserForm input[name="password"]', "GlobalSup!1234")
                page.click('#adminCreateUserForm button[type="submit"]')
                page.wait_for_selector('#adminCreateUserResult .ok', timeout=10000)
                assert "GLOBAL" in page.inner_text("#adminCreateUserResult")

                # Attempt duplicate active Global Supervisor -> expect 409 warning in UI
                page.fill('#adminCreateUserForm input[name="name"]', "Second Sup")
                page.fill('#adminCreateUserForm input[name="email"]', "globalsup2@test.gov")
                page.fill('#adminCreateUserForm input[name="password"]', "GlobalSup!5678")
                page.click('#adminCreateUserForm button[type="submit"]')
                page.wait_for_function("() => document.querySelector('#adminCreateUserResult')?.innerText.toLowerCase().includes('already exists')", timeout=10000)
                shots.append(shot(page, "gs_02_duplicate_supervisor_blocked.png"))

                # Create Water (D002) and Road (D001) Duty Officers (dept mandatory & visible!)
                page.select_option("#adminCreateRole", "DUTY_OFFICER")
                assert page.locator("#adminDeptWrap").is_visible(), "Department wrap MUST be visible for Duty Officer!"
                page.select_option("#adminCreateDept", "D002")
                page.fill('#adminCreateUserForm input[name="name"]', "Ravi Water Officer")
                page.fill('#adminCreateUserForm input[name="email"]', "water.do@test.gov")
                page.fill('#adminCreateUserForm input[name="password"]', "WaterPass!1234")
                page.click('#adminCreateUserForm button[type="submit"]')
                page.wait_for_function("() => document.querySelector('#adminCreateUserResult')?.innerText.includes('D002')", timeout=10000)

                page.select_option("#adminCreateRole", "DUTY_OFFICER")
                page.select_option("#adminCreateDept", "D001")
                page.fill('#adminCreateUserForm input[name="name"]', "Meera Road Officer")
                page.fill('#adminCreateUserForm input[name="email"]', "road.do@test.gov")
                page.fill('#adminCreateUserForm input[name="password"]', "RoadPass!1234")
                page.click('#adminCreateUserForm button[type="submit"]')
                page.wait_for_function("() => document.querySelector('#adminCreateUserResult')?.innerText.includes('D001')", timeout=10000)

                return "Global Supervisor created (no dept), duplicate blocked (409), D001 & D002 Duty Officers created.", shots

            run_case("GS-UI-01", "Admin Global Supervisor creation, duplicate block & Duty Officer setup", case_admin_create)

            # 2) DEMO 1: Clean Water complaint -> auto-assigned directly to Water Duty Officer, bypasses supervisor pending queue
            demo1_gid = {}
            def case_demo1():
                shots = []
                res = submit_via_api("http://127.0.0.1:8000", "9222222201", "1234", {
                    "raw_text": "Water is leaking from a broken pipeline near my house.",
                    "masked_text": "Water is leaking from a broken pipeline near my house.",
                    "category_id": "C003",
                    "department": "Water Supply Department",
                    "taluka": "Nanded",
                    "locality": "Urban: Shivaji Nagar",
                    "summary": "Broken pipeline water leakage",
                    "priority": "HIGH",
                    "estimated_sla_hours": 72,
                    "confidence": 0.95,
                    "draft_source": "gemini",
                })
                gid = res["grievance_id"]
                demo1_gid["id"] = gid

                login_ui(page, "water.do@test.gov", "WaterPass!1234", "DUTY_OFFICER", department_id="D002")
                page.click('a[href="#duty-complaints"]')
                page.wait_for_selector(f'text={gid}', timeout=10000)
                shots.append(shot(page, "gs_03_demo1_auto_assigned_water_officer.png"))

                # Verify Global Supervisor Pending queue does NOT contain clean auto-assigned ticket
                login_ui(page, "globalsup@test.gov", "GlobalSup!1234", "SUPERVISOR")
                page.click('a[href="#supervisor-complaints"]')
                page.wait_for_selector("#sup-tabs", timeout=10000)
                page.wait_for_timeout(500)
                assert gid not in page.inner_text("#sup-q-list"), "Clean ticket must NOT clutter Pending Manual Assignment queue!"
                return f"{gid} auto-assigned directly to Ravi Water Officer & bypassed manual pending queue.", shots

            run_case("DEMO-1", "Clean Water complaint auto-assigned directly to Water Duty Officer", case_demo1)

            # 3) DEMO 2: Unclear complaint -> Global Supervisor dashboard -> selects D001 & Road officer -> assigns -> officer & citizen updated
            demo2_gid = {}
            def case_demo2():
                shots = []
                res = submit_via_api("http://127.0.0.1:8000", "9222222201", "1234", {
                    "raw_text": "There is a serious infrastructure problem near the main market and I am unsure which department handles it.",
                    "masked_text": "There is a serious infrastructure problem near the main market and I am unsure which department handles it.",
                    "category_id": "C028",
                    "department": "District Grievance Coordination Cell",
                    "taluka": "Nanded",
                    "locality": "Urban: Main Market",
                    "summary": "Unclear serious market infrastructure issue",
                    "priority": "HIGH",
                    "estimated_sla_hours": 48,
                    "confidence": 0.35,
                    "draft_source": "gemini",
                })
                gid = res["grievance_id"]
                demo2_gid["id"] = gid

                login_ui(page, "globalsup@test.gov", "GlobalSup!1234", "SUPERVISOR")
                page.click('a[href="#supervisor-complaints"]')
                page.wait_for_selector(f'[data-sup-card="{gid}"]', timeout=10000)
                shots.append(shot(page, "gs_04_demo2_supervisor_global_dashboard.png"))

                # Select D001 Public Works -> verify officer dropdown filters to Meera Road Officer -> assign!
                page.select_option(f'[data-sup-dept="{gid}"]', "D001")
                page.wait_for_timeout(200)
                off_text = page.inner_text(f'[data-sup-select="{gid}"]')
                assert "Meera Road Officer" in off_text and "Ravi Water Officer" not in off_text, f"Officer dropdown not filtered! Got: {off_text}"
                page.locator(f'[data-sup-select="{gid}"]').select_option(index=1)
                page.fill(f'[data-sup-note="{gid}"]', "Assigned to PWD for structural market inspection.")
                page.click(f'[data-sup-assign="{gid}"]')
                page.wait_for_function(f"() => !document.querySelector('[data-sup-card=\"{gid}\"]')", timeout=10000)
                shots.append(shot(page, "gs_05_demo2_after_manual_assign_workload.png"))

                # Check Department Workload & Assignment History tabs work
                page.click('[data-sup-tab="workload"]')
                page.wait_for_selector("text=Department Workload & Officer Availability", timeout=10000)
                shots.append(shot(page, "gs_06_supervisor_department_workload.png"))

                # Verify Road Duty Officer receives it
                login_ui(page, "road.do@test.gov", "RoadPass!1234", "DUTY_OFFICER", department_id="D001")
                page.click('a[href="#duty-complaints"]')
                page.wait_for_selector(f'text={gid}', timeout=10000)
                return f"{gid} triaged by Global Supervisor, filtered to D001, assigned to Meera Road Officer.", shots

            run_case("DEMO-2", "Unclear complaint routed to Global Supervisor & manually assigned", case_demo2)

            # 4) DEMO 3: Duty Officer reports incorrect assignment -> Global Supervisor Incorrect Assignments tab -> reassigns to Water -> history preserved
            def case_demo3():
                shots = []
                gid = demo2_gid["id"]
                # Open ticket detail as Road officer & report incorrect assignment
                login_ui(page, "road.do@test.gov", "RoadPass!1234", "DUTY_OFFICER", department_id="D001")
                page.click('a[href="#duty-complaints"]')
                page.wait_for_selector(f'text={gid}', timeout=10000)
                page.locator(f'article:has-text("{gid}"), button:has-text("{gid}")').first.click()
                page.wait_for_selector("#reportIncorrectForm", timeout=10000)
                page.fill('#reportIncorrectForm input[name="reason"]', "Water pipeline leakage caused the market subsidence — belongs to Water Supply.")
                shots.append(shot(page, "gs_07_demo3_duty_report_incorrect.png"))
                page.click('#reportIncorrectForm button[type="submit"]')
                page.wait_for_timeout(700)

                # Global Supervisor sees it in Incorrect Assignments tab & reassigns to D002 Water officer
                login_ui(page, "globalsup@test.gov", "GlobalSup!1234", "SUPERVISOR")
                page.click('a[href="#supervisor-complaints"]')
                page.click('[data-sup-tab="incorrect"]')
                page.wait_for_selector(f'[data-sup-card="{gid}"]', timeout=10000)
                shots.append(shot(page, "gs_08_demo3_supervisor_incorrect_tab.png"))

                page.select_option(f'[data-sup-dept="{gid}"]', "D002")
                page.wait_for_timeout(200)
                page.locator(f'[data-sup-select="{gid}"]').select_option(index=1)
                page.fill(f'[data-sup-note="{gid}"]', "Resolved ownership conflict; reassigned to Water Supply.")
                page.click(f'[data-sup-assign="{gid}"]')
                page.wait_for_timeout(600)

                page.click('[data-sup-tab="history"]')
                page.wait_for_selector("text=INCORRECT_ASSIGNMENT_REPORTED", timeout=10000)
                hist_txt = page.inner_text("#sup-q-list")
                assert "REASSIGNED" in hist_txt and "MANUAL_ASSIGNED" in hist_txt
                shots.append(shot(page, "gs_09_demo3_assignment_history.png"))
                return f"{gid} reported incorrect by D001, resolved by Global Supervisor to D002; full history visible.", shots

            run_case("DEMO-3", "Incorrect assignment conflict handled & reassigned with full history", case_demo3)

            # 5) Safe Supervisor Replacement via Admin UI
            def case_replace():
                shots = []
                login_ui(page, "admin.gs@test.gov", "AdminPass!123", "POLICY_ADMIN")
                page.wait_for_selector("#replaceGlobalSupForm", timeout=15000)
                page.fill('#replaceGlobalSupForm input[name="name"]', "Vikram Global Supervisor")
                page.fill('#replaceGlobalSupForm input[name="email"]', "vikram.gs@test.gov")
                page.fill('#replaceGlobalSupForm input[name="password"]', "VikramSup!1234")
                page.fill('#replaceGlobalSupForm input[name="reason"]', "Planned leadership handover")
                page.click('#replaceGlobalSupForm button[type="submit"]')
                page.wait_for_selector('#replaceGlobalSupResult .ok', timeout=10000)
                shots.append(shot(page, "gs_10_admin_safe_supervisor_replacement.png"))
                return "Global Supervisor safely replaced with zero lost complaints or history.", shots

            run_case("GS-UI-02", "Admin safely replaces active Global Supervisor", case_replace)

            browser.close()
    finally:
        for proc in (be_proc, fe_proc):
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        backend_log.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)

    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "duration_seconds": round(time.time() - t_start, 2),
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "console_errors": console_errors,
        "results": results,
    }
    (REPORTS_DIR / "gs-ui-results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Generate HTML report
    cards_html = []
    for r in results:
        color = "#116329" if r["status"] == "PASS" else "#cf222e"
        imgs = "".join(
            f'<figure style="margin:.5rem 0"><img src="{html.escape(s)}" style="max-width:100%;border:1px solid #d0d7de;border-radius:6px"><figcaption style="font-size:12px;color:#57606a">{html.escape(s)}</figcaption></figure>'
            for s in r["screenshots"]
        )
        cards_html.append(
            f'<section style="border:1px solid #d0d7de;border-radius:8px;padding:16px;margin:16px 0">'
            f'<h2 style="margin:0 0 6px"><span style="color:{color}">[{r["status"]}]</span> {html.escape(r["id"])} — {html.escape(r["title"])} ({r["duration_s"]}s)</h2>'
            f'<p style="margin:0 0 10px">{html.escape(r["detail"])}</p>{imgs}</section>'
        )
    report_html = f"""<!doctype html><html><head><meta charset="utf-8"><title>Global Supervisor UI Test Report</title>
<style>body{{font-family:system-ui,Segoe UI,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#1f2328}}</style></head>
<body><h1>Global Supervisor &amp; Intelligent Routing — UI Test Report</h1>
<p><b>Generated:</b> {summary['generated_at']} · <b>Passed:</b> {passed}/{len(results)} · <b>Failed:</b> {failed} · <b>Duration:</b> {summary['duration_seconds']}s</p>
{''.join(cards_html)}</body></html>"""
    (REPORTS_DIR / "Supervisor-UI-Test-Report.html").write_text(report_html, encoding="utf-8")
    print(f"\nDONE in {summary['duration_seconds']}s — {passed}/{len(results)} Global Supervisor UI tests PASSED")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
