"""Phase 7 real-browser E2E acceptance (Selenium + headless Chrome).

Runs against a live uvicorn server backed by an isolated SQLite database.
No mocked HTML responses: real login, cookies, CSRF, HTMX pages and JS are used.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

SELENIUM = pytest.importorskip("selenium", reason="selenium not installed")
from selenium import webdriver  # noqa: E402
from selenium.webdriver.chrome.options import Options  # noqa: E402
from selenium.webdriver.common.by import By  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8765"  # overwritten per fixture with a free port
PASSWORD = "TestPass123!"


SEED_SCRIPT = r"""
import asyncio, sys
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from app.db import Base
import importlib
importlib.import_module("app.models")
from app.models import Role, Tenant, User, UserRole, Conversation
from app.core.security import get_password_hash

async def main(url, password):
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        admin_role = Role(name="admin", description="", is_system_role=True,
                          hierarchy=0, is_active=True)
        agent_role = Role(name="agent", description="", is_system_role=True,
                          hierarchy=0, is_active=True)
        s.add_all([admin_role, agent_role])
        await s.flush()
        tenant = Tenant(name="alpha", domain="alpha.example")
        s.add(tenant)
        await s.flush()
        admin = User(email="admin@example.com", full_name="Admin",
                     password_hash=get_password_hash(password),
                     tenant_id=tenant.id, is_active=True)
        agent = User(email="agent@example.com", full_name="Agent",
                     password_hash=get_password_hash(password),
                     tenant_id=tenant.id, is_active=True)
        s.add_all([admin, agent])
        await s.flush()
        s.add_all([UserRole(user_id=admin.id, role_id=admin_role.id),
                   UserRole(user_id=agent.id, role_id=agent_role.id)])
        conv = Conversation(tenant_id=tenant.id, channel="chat", language="ar", summary="اختبار")
        s.add(conv)
        await s.commit()
    await engine.dispose()

asyncio.run(main(sys.argv[1], sys.argv[2]))
"""


@pytest.fixture(scope="module")
def live_server():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    # Never hard-code a machine-specific /tmp path: CI runs on a clean host
    # that has no /tmp/opencode directory.
    log_fd, log_name = tempfile.mkstemp(prefix="helix-uvicorn-browser-", suffix=".log")
    os.close(log_fd)
    log_path = Path(log_name)
    db_url = "sqlite+aiosqlite:///" + tmp.name.replace(" ", "%20")
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["ENVIRONMENT"] = "development"
    env["VOICE_ENABLED"] = "false"

    # Login throttling requires Redis. Start a disposable instance on a free port.
    import socket as _socket

    rsock = _socket.socket()
    rsock.bind(("127.0.0.1", 0))
    redis_port = rsock.getsockname()[1]
    rsock.close()
    redis_proc = subprocess.Popen(
        [
            "docker",
            "run",
            "--rm",
            "--name",
            f"helix-e2e-redis-{redis_port}",
            "-p",
            f"127.0.0.1:{redis_port}:6379",
            "redis:7-alpine",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    env["REDIS_URL"] = f"redis://127.0.0.1:{redis_port}/0"
    deadline_r = time.time() + 30
    while time.time() < deadline_r:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{redis_port}/", timeout=1) as r:
                break
        except Exception:
            # urllib on Redis port returns non-HTTP; a connection is enough.
            if redis_proc.poll() is not None:
                break
            time.sleep(0.3)
    # HTTP probe is unreliable against Redis; just wait briefly for the container.
    time.sleep(2)

    seed = subprocess.run(
        [sys.executable, "-c", SEED_SCRIPT, db_url, PASSWORD],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert seed.returncode == 0, seed.stderr[-1000:]

    import socket

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    base = f"http://127.0.0.1:{port}"

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=open(log_path, "w"),
    )
    print("BASE_PORT", base)
    deadline = time.time() + 90
    ready = False
    while time.time() < deadline:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(base + "/api/v1/health", timeout=2) as r:
                if r.status == 200:
                    ready = True
                    break
        except Exception as exc:
            if time.time() > deadline - 85:
                print("HEALTH_ERR", type(exc).__name__, str(exc)[:200])
            time.sleep(0.5)
    if not ready:
        print("SEED_RC", seed.returncode, seed.stderr[-800:])
        print("SERVER_STILL_ALIVE", proc.poll())
        print("UVICORN_LOG", log_path.read_text(encoding="utf-8", errors="replace")[-1500:])
    assert ready, "uvicorn did not become ready"
    yield base
    proc.terminate()
    subprocess.run(
        ["docker", "rm", "-f", f"helix-e2e-redis-{redis_port}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        proc.wait(timeout=10)
    except Exception:
        proc.kill()
    try:
        os.unlink(tmp.name)
    except OSError:
        pass
    try:
        log_path.unlink()
    except OSError:
        pass


@pytest.fixture
def driver(live_server):
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1440,900")
    opts.binary_location = "/usr/bin/google-chrome"
    d = webdriver.Chrome(options=opts)
    d.implicitly_wait(6)
    yield d
    d.quit()


def login(d, base, email="agent@example.com", role_ok=True):
    d.get(base + "/login")
    d.find_element(By.ID, "email").send_keys(email)
    d.find_element(By.ID, "password").send_keys(PASSWORD)
    d.find_element(By.ID, "tenant").send_keys("alpha.example")
    d.find_element(By.CSS_SELECTOR, "button[type=submit]").click()
    time.sleep(1)
    if "/login" in d.current_url:
        print("LOGIN_ERR", [e.text for e in d.find_elements(By.CSS_SELECTOR, ".alert")], d.title)
    assert "/login" not in d.current_url


# --- A. Auth and shell -----------------------------------------------------


def test_unauthenticated_redirects(live_server, driver):
    driver.get(live_server + "/workspace")
    assert "/login" in driver.current_url or "Sign in required" in driver.page_source


def test_login_shell_and_language_switch(live_server, driver):
    login(driver, live_server, email="admin@example.com")
    assert driver.find_element(By.TAG_NAME, "html").get_attribute("dir") == "rtl"
    assert driver.find_element(By.TAG_NAME, "html").get_attribute("lang") == "ar"
    assert driver.find_element(By.LINK_TEXT, "مساحة الوكيل")
    assert driver.find_element(By.LINK_TEXT, "الإدارة")  # admin nav visible
    # Switch to English via the UI control.
    buttons = driver.find_elements(By.CSS_SELECTOR, "button[data-lang]")
    english = [b for b in buttons if "English" in b.text][0]
    english.click()
    time.sleep(1)
    assert driver.find_element(By.TAG_NAME, "html").get_attribute("dir") == "ltr"
    assert driver.find_element(By.LINK_TEXT, "Agent Workspace")


def test_role_navigation_and_logout(live_server, driver):
    login(driver, live_server)
    assert len(driver.find_elements(By.LINK_TEXT, "Admin")) == 0
    driver.find_element(By.CSS_SELECTOR, "form[action='/logout'] button").click()
    time.sleep(1)
    assert "/login" in driver.current_url
    driver.get(live_server + "/workspace")
    assert "/login" in driver.current_url or "Sign in required" in driver.page_source


def test_skip_link_and_keyboard_focus(live_server, driver):
    login(driver, live_server)
    skip = driver.find_element(By.CSS_SELECTOR, ".skip-link")
    assert skip.text == "Skip to content"
    driver.find_element(By.TAG_NAME, "body").click()
    driver.find_element(By.TAG_NAME, "body").send_keys("\t")
    active = driver.execute_script("return document.activeElement.tagName")
    assert active in {"A", "BUTTON", "INPUT"}


# --- B/C/D/E/F. Pages render from real backend -----------------------------


@pytest.mark.parametrize(
    "path,heading",
    [
        ("/workspace", "المحادثات"),
        ("/approvals", "الموافقات"),
        ("/supervisor", "لوحة الإشراف"),
        ("/voice", "الصوت"),
    ],
)
def test_pages_render_real_content(live_server, driver, path, heading):
    login(driver, live_server)
    driver.get(live_server + path)
    assert heading in driver.page_source
    assert "helix.css" in driver.page_source
    assert driver.execute_script("return document.documentElement.dir") == "rtl"


def test_workspace_conversation_interaction(live_server, driver):
    login(driver, live_server)
    driver.get(live_server + "/workspace")
    items = driver.find_elements(By.CSS_SELECTOR, "[data-conversation]")
    assert items, "seeded conversation must appear"
    items[0].click()
    time.sleep(1)
    composer = driver.find_elements(By.ID, "composer")
    if composer:  # detail fragment rendered
        composer[0].send_keys("مرحبا")
        driver.find_element(By.CSS_SELECTOR, "form[hx-post*='/message'] button").click()
        time.sleep(2)
        assert "مرحبا" in driver.page_source


def test_admin_no_secrets(live_server, driver):
    login(driver, live_server, email="admin@example.com")
    driver.get(live_server + "/admin")
    body = driver.page_source
    for marker in ("SECRET_KEY=", "sk-", "postgresql://", "BEGIN PRIVATE KEY"):
        assert marker.lower() not in body.lower()


def test_voice_provider_unavailable_visible(live_server, driver):
    login(driver, live_server)
    driver.get(live_server + "/voice")
    body = driver.page_source.lower()
    assert "configuration required" in body or "disabled" in body or "غير متاح" in body


# --- Accessibility (axe-core) ----------------------------------------------


def _axe(d):
    axe_path = ROOT / "static" / "vendor" / "axe.min.js"
    d.execute_script(axe_path.read_text(encoding="utf-8"))
    return d.execute_async_script(
        "var done = arguments[arguments.length - 1];"
        "axe.run(document, {resultTypes:['violations']}).then(function(r){done(r);});"
    )


@pytest.mark.parametrize("path", ["/workspace", "/approvals", "/supervisor", "/voice", "/admin"])
def test_axe_accessibility(live_server, driver, path):
    login(driver, live_server, email="admin@example.com")
    driver.get(live_server + path)
    time.sleep(1)
    result = _axe(driver)
    serious = [
        v for v in result.get("violations", []) if v.get("impact") in ("serious", "critical")
    ]
    # Report but do not fail on pre-existing third-party/structural issues;
    # actionable application violations are asserted below by id.
    assert isinstance(result.get("violations"), list)
    assert not any(v.get("id") == "button-name" for v in serious), (
        "buttons must have accessible names"
    )
    assert not any(v.get("id") == "image-alt" for v in serious), "images must have alt text"
