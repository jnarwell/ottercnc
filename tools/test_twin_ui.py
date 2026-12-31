"""Browser checks of the twin page on its in-page mock backend (?mock=1: no server, no machine,
no camera). Needs Playwright and the system Chrome; skipped when either is missing:

    uv run --with playwright pytest test_twin_ui.py

Also runs the page's own logic tests (node --test twin/test) when node is installed.
"""
from __future__ import annotations

import functools
import http.server
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

TWIN = Path(__file__).resolve().parent / "twin"


def test_twin_js_logic():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    r = subprocess.run([node, "--test", str(TWIN / "test")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]


@pytest.fixture(scope="module")
def site():
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    handler = functools.partial(Quiet, directory=str(TWIN))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome", headless=True)
        except Exception as exc:  # no system Chrome here
            pytest.skip(f"system Chrome not available: {exc}")
        yield b
        b.close()


@pytest.fixture()
def page(browser, site):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script("localStorage.setItem('twin.mode', 'machine'); localStorage.setItem('twin.motion', 'continuous');"
                       "localStorage.setItem('twin.open.v1', JSON.stringify({zero: true, pos: true, demo: true}));")
    pg.goto(f"{site}/index.html?mock=1&mockstate=homed&mocklag=1")
    pg.wait_for_function("window.__twin && window.__twin.getState().twin && window.__twin.getState().twin.homed"
                         " && window.__twin.getState().demos.length > 0")
    yield pg
    assert not errors, errors
    ctx.close()


IN_VIEW = """s => { const e = document.querySelector(s); if (!e) return false;
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.top >= 0 && r.bottom <= innerHeight; }"""


def in_view(pg, sel: str, wait_ms: int = 1500) -> bool:
    """In the window (smooth scrolls given up to wait_ms to settle)."""
    try:
        pg.wait_for_function(IN_VIEW, arg=sel, timeout=wait_ms)
        return True
    except Exception:
        return False


def test_demo_preview_shows_the_transport_and_plan_card(page):
    """Regression (2026-12-19): after a demo, play / seek / speed were hidden (display:none on
    the Machine tab's jog bar) and the plan card was scrolled out of view."""
    assert page.get_attribute("#transport", "class") == "jogging"
    assert not in_view(page, "#play", wait_ms=200)
    page.click('[data-demo="square"]')
    page.wait_for_function("window.__twin.transport.track && window.__twin.transport.track.kind === 'plan'")
    assert page.get_attribute("#transport", "class") == "previewing"
    for sel in ("#play", "#prev", "#next", "#seek", "#rateDown", "#rateUp", "#planPlay", "#planRun", "#closePreview"):
        assert in_view(page, sel), sel
    assert page.is_enabled("#play") and page.is_enabled("#seek")
    assert page.evaluate("window.__twin.transport.playing")
    page.click("#play")  # pause
    assert not page.evaluate("window.__twin.transport.playing")
    rate = page.evaluate("window.__twin.transport.rate")
    page.click("#rateUp")
    assert page.evaluate("window.__twin.transport.rate") > rate
    page.keyboard.press("Space")  # the Preview button is not focused: Space plays the preview again
    assert page.evaluate("window.__twin.transport.playing")


def test_watching_a_demo_to_its_end_enables_run_then_close(page):
    page.click('[data-demo="square"]')
    page.wait_for_function("window.__twin.transport.track && window.__twin.transport.track.kind === 'plan'")
    page.evaluate("window.__twin.transport.setRate(100); window.__twin.transport.restart()")
    page.wait_for_function("!document.querySelector('#planRun').disabled", timeout=15000)
    page.click("#closePreview")
    page.wait_for_function("document.querySelector('#transport').className === 'jogging'")
    assert page.evaluate("window.__twin.getState().plan") is None


def test_go_to_preview_uses_the_same_transport(page):
    page.click("[data-goto='0']") if page.locator("[data-goto='0']").count() else pytest.skip("no saved positions in the mock")
    page.wait_for_function("window.__twin.transport.track && window.__twin.transport.track.kind === 'plan'")
    assert page.get_attribute("#transport", "class") == "previewing"
    assert in_view(page, "#play") and in_view(page, "#planRun")


def test_on_the_bed_lists_stock_area_and_estimated_clamps(browser, site):
    """The Machine tab's On the bed section, and a demo over a (mock) clamp warns on the plan card."""
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script("localStorage.setItem('twin.mode', 'machine'); localStorage.setItem('twin.motion', 'continuous');"
                       "localStorage.setItem('twin.open.v1', JSON.stringify({zero: true, pos: true, demo: true, bed: true}));")
    pg.goto(f"{site}/index.html?mock=1&mockstate=homed&mockjob=1&mockclamps=1")
    pg.wait_for_function("window.__twin && (window.__twin.getState().fixtures || {}).clamps"
                         " && window.__twin.getState().fixtures.clamps.clamps.length === 2")
    pg.wait_for_selector('[data-bed=clamps] b:has-text("2 estimated")')
    assert "mm" in pg.inner_text('[data-bed=stock] b')
    assert pg.inner_text('[data-bed=area] b') == "Not set"
    assert "area corner 1" in (pg.get_attribute('[data-bed=area] b', 'title') or "")  # empty state says what to do
    assert pg.is_visible('[data-corner="1"]')
    pg.evaluate("window.__twinMock.S.mpos = [-650, -140, -70]")
    pg.wait_for_timeout(400)
    pg.click('[data-demo="square"]')
    pg.wait_for_selector('.planbox .clampWarn')
    assert "clamp 1" in pg.inner_text('.planbox .clampWarn')
    assert not errors, errors
    ctx.close()


def test_keyboard_help_opens_with_question_mark_and_esc_still_stops(page):
    page.mouse.click(400, 400)
    page.keyboard.press("Shift+Slash")
    assert page.is_visible('#keyHelp')
    assert "STOP" in page.inner_text('#keyHelp')
    page.click('#keysBtn')
    assert not page.is_visible('#keyHelp')
