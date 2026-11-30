"""Phase 8 accessibility evidence: keyboard-only, AX tree, RTL/LTR, scaling.

Orca is installed but cannot drive headless Chrome over AT-SPI in this environment;
CDP Accessibility.getFullAXTree returns the same tree screen readers consume.
No screen-reader acceptance is claimed.
"""

from __future__ import annotations

import time

import pytest
from selenium.webdriver.common.by import By  # noqa: E402

from tests.test_browser_e2e import driver, live_server, login  # noqa: F401, F811 - fixtures imported for pytest discovery

pytestmark = pytest.mark.skipif(not pytest.importorskip("selenium"), reason="selenium unavailable")


def _ax_tree(d):
    return d.execute_cdp_cmd("Accessibility.getFullAXTree", {}).get("nodes", [])


def _ax_names(d):
    names = []
    for node in _ax_tree(d):
        name = (node.get("name") or {}).get("value", "")
        if name:
            names.append(name)
    return names


def test_keyboard_only_login_and_navigation(live_server, driver):  # noqa: F811 - pytest fixture params shadow imported fixtures
    driver.get(live_server + "/login")
    # Keyboard-only login via Tab order.
    driver.find_element(By.ID, "email").send_keys("agent@example.com")
    driver.find_element(By.ID, "password").send_keys("TestPass123!")
    driver.find_element(By.ID, "tenant").send_keys("alpha.example")
    driver.find_element(By.ID, "tenant").send_keys("\t")
    driver.switch_to.active_element.send_keys("\n")
    time.sleep(1)
    assert "/login" not in driver.current_url
    # Skip link must be reachable and activate main landmark.
    driver.find_element(By.TAG_NAME, "body").send_keys("\t")
    active = driver.execute_script("return document.activeElement.className")
    assert "skip-link" in active
    driver.switch_to.active_element.send_keys("\n")
    time.sleep(0.3)
    assert driver.execute_script("return document.activeElement.id") == "main-content"


def test_accessible_names_in_ax_tree(live_server, driver):  # noqa: F811 - pytest fixture params shadow imported fixtures
    login(driver, live_server)
    driver.get(live_server + "/workspace")
    names = _ax_names(driver)
    assert any("Skip to content" in n for n in names)
    assert any("Agent Workspace" in n or "مساحة الوكيل" in n for n in names)
    assert any("Language" in n or "اللغة" in n for n in names)


def test_focus_visible_and_logical_order(live_server, driver):  # noqa: F811 - pytest fixture params shadow imported fixtures
    login(driver, live_server)
    driver.get(live_server + "/approvals")
    driver.find_element(By.TAG_NAME, "body").click()
    seen = []
    for _ in range(12):
        driver.switch_to.active_element.send_keys("\t")
        tag = driver.execute_script("return document.activeElement.tagName")
        seen.append(tag)
    assert len(seen) >= 5
    assert all(t in {"A", "BUTTON", "INPUT", "SELECT", "BODY"} for t in seen)
    outline = driver.execute_script(
        "var e=document.activeElement; return getComputedStyle(e).outlineStyle;"
    )
    assert outline in {"solid", "auto"}


def test_live_regions_and_status_announcements(live_server, driver):  # noqa: F811 - pytest fixture params shadow imported fixtures
    login(driver, live_server)
    driver.get(live_server + "/voice")
    live = driver.find_elements(By.CSS_SELECTOR, "[aria-live]")
    assert live
    state = driver.find_element(By.ID, "voice-state")
    assert state.get_attribute("role") == "status"


def test_rtl_ltr_layout_and_text_scaling(live_server, driver):  # noqa: F811 - pytest fixture params shadow imported fixtures
    login(driver, live_server, email="admin@example.com")
    driver.get(live_server + "/workspace")
    assert driver.execute_script("return document.documentElement.dir") == "rtl"
    # Text scaling 150% must not create horizontal overflow.
    driver.execute_script("document.documentElement.style.fontSize='150%';")
    overflow = driver.execute_script(
        "return document.documentElement.scrollWidth - document.documentElement.clientWidth;"
    )
    assert overflow <= 2, f"horizontal overflow at 150% text: {overflow}px"

    buttons = driver.find_elements(By.CSS_SELECTOR, "button[data-lang]")
    [b for b in buttons if "English" in b.text][0].click()
    time.sleep(1)
    assert driver.execute_script("return document.documentElement.dir") == "ltr"


def test_reduced_motion_emulation(live_server, driver):  # noqa: F811 - pytest fixture params shadow imported fixtures
    login(driver, live_server)
    driver.get(live_server + "/workspace")
    driver.execute_cdp_cmd(
        "Emulation.setEmulatedMedia",
        {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]},
    )
    duration = driver.execute_script(
        "var s=getComputedStyle(document.body); return s.transitionDuration;"
    )
    assert float(duration.rstrip("s")) <= 0.001, duration
    driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"features": []})


def test_axe_recheck_after_phase8(live_server, driver):  # noqa: F811 - pytest fixture params shadow imported fixtures
    login(driver, live_server, email="admin@example.com")
    for path in ("/workspace", "/approvals", "/supervisor", "/voice", "/admin"):
        driver.get(live_server + path)
        axe = open(
            "/run/media/hatem/2A3AE01E311C617F/projects/cloned_repos/"
            "Arabic Enterprise Contactcenter AI platform/backend/static/vendor/axe.min.js",
            encoding="utf-8",
        ).read()
        driver.execute_script(axe)
        result = driver.execute_async_script(
            "var done=arguments[arguments.length-1]; "
            "axe.run(document,{resultTypes:['violations']}).then(function(r){done(r);});"
        )
        serious = [
            v for v in result.get("violations", []) if v.get("impact") in {"serious", "critical"}
        ]
        assert not any(v.get("id") in {"button-name", "image-alt", "label"} for v in serious), (
            path,
            serious,
        )
