"""Browser checks of Studio (/studio/). Starts its own simulated server (gserve --sim on a free
port, never 8765; no hardware, camera or microphone; Studio settings in a temp file) and drives the
page with Playwright and the system Chrome. Skipped when either is missing:

    uv run --with playwright pytest test_studio_ui.py

Covers the decided flow (STUDIO-FLOW.md): first run on fresh settings, Control locked until a
machine exists, the tab row (new, close with Save / Don't save / Cancel, reorder, Recent), no
ribbon or workspace switcher, no native <select> / range inputs, the Machines page, a job from
plate to plan to setup / cut / check, the AI assistant switch and the guide pane, G-code import,
the Control jog pad and hold-to-confirm in sim, the command palette, and ?mock=1.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent
# a refused action (409/400/403) is shown to the operator; Chrome also logs the response status
IGNORED_CONSOLE = ("favicon", "status of 409", "status of 400", "status of 403")


def _free_port() -> int:
    from conftest import free_port
    return free_port()  # gserve --sim: 8830-8839 only


_SESSIONS: dict[str, str] = {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


def _exchange(launch: str) -> str:
    """The one-time link gserve prints, exchanged for the person's session cookie (name=value).
    A plain GET of /studio/ gets none: the server gates callers without it like an agent."""
    try:
        urllib.request.build_opener(_NoRedirect).open(launch, timeout=20)
    except urllib.error.HTTPError as e:
        if e.code == 303:
            return (e.headers.get("Set-Cookie") or "").split(";")[0]
        raise
    raise AssertionError("the launch link did not answer with the session")


def _ui_cookie(base: str) -> str:
    return _SESSIONS[base]


def _http(base: str, method: str, path: str, body: dict | None = None, headers: dict | None = None):
    hd = {"Content-Type": "application/json", **(headers or {})}
    if not any(k.lower() == "x-studio-agent" for k in hd):
        hd["Cookie"] = _ui_cookie(base)
    req = urllib.request.Request(base + path, method=method, data=None if body is None else json.dumps(body).encode(), headers=hd)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture(scope="module")
def settings_file(tmp_path_factory):
    return tmp_path_factory.mktemp("studio") / "settings.json"


@pytest.fixture(scope="module")
def server(settings_file):
    port = _free_port()
    assert port != 8765
    # the terminal's Install / Run buttons run stand-ins here, never Anthropic's installer or Claude Code
    d = settings_file.parent
    claude = d / "bin" / "claude"
    (d / "claude-standin").write_text("#!/bin/sh\necho CLAUDE-STANDIN in $(pwd)\nexec sh\n")
    (d / "install-standin.sh").write_text(
        f"#!/bin/sh\necho Stand-in installer\nmkdir -p '{claude.parent}'\n"
        f"cp '{d / 'claude-standin'}' '{claude}'\nchmod +x '{claude}'\necho INSTALL-DONE-$((40+2))\n")
    # its own data folder: servers of parallel workers shared the repo's jobs/ and overwrote each
    # other's "Plate" (saves that never landed, a feature that changed back), and wrote into the repo
    (d / "data").mkdir(exist_ok=True)
    env = {**os.environ, "STUDIO_SETTINGS": str(settings_file), "STUDIO_DATA_ROOT": str(d / "data"),
           "STUDIO_TERMINAL_INSTALL_CMD": f"sh '{d / 'install-standin.sh'}'",
           "STUDIO_TERMINAL_CLAUDE_BIN": str(claude), "STUDIO_TERMINAL_DIR": str(d / "assistant"), "SHELL": "/bin/sh"}
    proc = subprocess.Popen([sys.executable, "gserve.py", "--sim", "--port", str(port), "--no-record", "--no-mic"],
                            cwd=TOOLS, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    base = f"http://localhost:{port}"
    try:
        launch, seen = None, []
        deadline = time.time() + 60
        while launch is None and time.time() < deadline:
            line = proc.stdout.readline().decode(errors="replace")
            if not line and proc.poll() is not None:
                pytest.fail(f"gserve --sim exited: {''.join(seen)[-2000:]}")
            seen.append(line)
            if line.startswith("Open Studio: "):
                launch = line.split(": ", 1)[1].strip()
        if launch is None:
            pytest.fail("gserve --sim did not come up")
        threading.Thread(target=proc.stdout.read, daemon=True).start()  # keep the pipe drained
        _SESSIONS[base] = _exchange(launch)
        yield base
    finally:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)


def _fresh(settings_file):
    """Settings as on a first launch."""
    settings_file.unlink(missing_ok=True)


def _set_up(server, settings_file):
    """Settings after first run: the simulator added, assistant off, no open tabs."""
    _fresh(settings_file)
    code, _ = _http(server, "POST", "/api/studio/machines", {"from": "this-server"})
    assert code == 200
    code, _ = _http(server, "POST", "/api/studio/settings", {"first_run_done": True, "goals": ["aluminium"]})
    assert code == 200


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


class Page:
    """A page plus the console errors and API requests it produced."""

    def __init__(self, browser, url: str, ready: str = "window.__studio && window.__studio.app"):
        self.ctx = browser.new_context(viewport={"width": 1600, "height": 960}, bypass_csp=True)  # string predicates need eval
        base = url.split("/studio/")[0]
        name, _, value = _ui_cookie(base).partition("=")
        self.ctx.add_cookies([{"name": name, "value": value, "url": base, "httpOnly": True, "sameSite": "Strict"}])
        self.pg = self.ctx.new_page()
        self.errors: list[str] = []
        self.calls: list[tuple[str, str, str]] = []
        self.pg.on("pageerror", lambda e: self.errors.append(f"pageerror: {e}"))
        self.pg.on("console", lambda m: m.type == "error" and not any(s in m.text for s in IGNORED_CONSOLE)
                   and self.errors.append(m.text))
        self.pg.on("request", lambda r: "/api/" in r.url and self.calls.append((r.method, r.url.split("/api/", 1)[1], r.post_data or "")))
        self.pg.add_init_script("localStorage.clear()")
        self.pg.goto(url)
        self.pg.wait_for_function(ready, timeout=20000)
        self.pg.wait_for_timeout(800)

    def ev(self, js: str):
        return self.pg.evaluate(js)

    def text(self, sel: str = "body") -> str:
        return self.ev(f"(document.querySelector({json.dumps(sel)}) || {{innerText: ''}}).innerText")

    def posts(self, path: str):
        return [json.loads(b or "{}") for m, p, b in self.calls if m == "POST" and p.split("?")[0] == path]

    def close(self):
        self.ctx.close()


@pytest.fixture()
def live(browser, server, settings_file):
    _set_up(server, settings_file)
    p = Page(browser, f"{server}/studio/")
    yield p
    p.close()


@pytest.fixture()
def mock(browser, server):
    p = Page(browser, f"{server}/studio/?mock=1&mockstate=homed")
    yield p
    p.close()


def _no_native_controls(p: Page):
    n = p.ev("document.querySelectorAll('select, input[type=range]').length")
    assert n == 0, "native <select> or range input in the DOM"


# ---------------------------------------------------------------- shell, first run, tabs

def _setup_page(p: Page, title: str):
    """The setup assistant shows the page with this heading."""
    p.pg.wait_for_selector(f".sa .sa-title:text-is({json.dumps(title)})", timeout=15000)


def _setup_continue(p: Page, label: str = "Continue"):
    """The page is answered: the primary button goes on."""
    btn = p.pg.locator(".sa .sa-foot .sa-next")
    assert btn.inner_text().strip() == label, btn.inner_text()
    btn.click()


def test_first_run_then_control_unlocks(browser, server, settings_file):
    """A beginner walks first run (the Mac-style setup assistant): units, a machine from the grid,
    the simulator on the connect page, the shop, the main material, the assistant left off, Don't
    share; lands on a connected simulator, and every answer is where the app reads it."""
    _fresh(settings_file)
    shutil.rmtree(settings_file.parent / "tester", ignore_errors=True)
    (settings_file.parent / "toollib.json").unlink(missing_ok=True)
    p = Page(browser, f"{server}/studio/")
    try:
        p.pg.wait_for_selector(".sa[role=dialog]", timeout=8000)
        _setup_page(p, "Welcome to OtterCNC")
        assert p.pg.locator(".sa .sa-x").count() == 0, "first run is finished, not closed"
        _setup_continue(p)

        _setup_page(p, "Choose your units")
        p.pg.click(".sa .sa-row:has-text('Millimetres')")
        _setup_continue(p)

        _setup_page(p, "What machine do you have?")
        assert p.pg.locator(".sa .sa-tile").count() >= 8, "a picture grid, not a list"
        assert p.pg.locator(".sa .sa-tile:has-text('Another router')").count() == 1
        p.pg.click(".sa .sa-tile:has-text('Shapeoko 4')")
        _setup_continue(p)

        # machine -> configuration: size (beds drawn to scale), spindle, add-ons
        _setup_page(p, "Which size is it?")
        assert p.pg.locator(".sa .sa-tile .sa-bed i").count() == 3, "each size draws its bed"
        assert p.pg.locator('.sa .sa-tile[aria-checked="true"]').count() == 0, "no size is the standard one"
        p.pg.click(".sa .sa-tile:has-text('XL'):not(:has-text('XXL'))")
        _setup_continue(p)
        _setup_page(p, "Which spindle does it have?")
        p.pg.click(".sa .sa-row:has-text('Carbide Compact Router')")
        _setup_continue(p)
        _setup_page(p, "What else is fitted?")
        assert p.pg.locator('.sa .sa-tile[aria-pressed="true"]:has-text("BitSetter")').count() == 0, "Carbide's S4 XL guide: optional"
        assert p.pg.locator('.sa .sa-tile[aria-pressed="true"]:has-text("None of these")').count() == 1
        _setup_continue(p)

        _setup_page(p, "Connect your machine")
        p.pg.wait_for_function("!/Looking for machines/.test(document.querySelector('.sa').innerText)", timeout=20000)
        p.pg.click(".sa .sa-row:has-text('The simulator')")
        _setup_continue(p)

        for title, t in (("Which cutters do you have?", "1/4\" end mill"), ("Which gauges do you have?", "Calipers")):
            _setup_page(p, title)
            p.pg.click(f".sa .sa-tile:has-text({json.dumps(t)})")
            _setup_continue(p)

        _setup_page(p, "What do you cut most?")
        p.pg.click(".sa .sa-tile:has-text('Aluminium')")
        _setup_continue(p)

        _setup_page(p, "Use an AI assistant?")
        _setup_continue(p)   # Not now is the answer already

        _setup_page(p, "Your data stays on this computer")
        p.pg.click(".sa .sa-row:has-text(\"Don't share\")")
        _setup_continue(p)

        _setup_page(p, "You're set up")
        assert "simulator is connected" in p.text(".sa")
        _setup_continue(p, "Get started")
        p.pg.wait_for_selector(".sa", state="detached", timeout=8000)
        p.pg.wait_for_timeout(800)

        st = json.loads(settings_file.read_text())
        sim = next(m for m in st["machines"] if m["connection"]["kind"] == "this-server")
        assert st["first_run_done"] and st["active_machine"] == sim["id"], "lands on the simulator"
        assert [m["name"] for m in st["machines"]] == ["Shapeoko 4 XL (simulator)"], "the simulator is the machine picked (776ce61)"
        assert st["equipment"] == ["tool_201", "calipers"], "the shop list is the one equipment list"
        assert st["material"] == "6061" and st["units"] == "mm"
        assert st.get("assistant", {}).get("enabled", False) is False, "the assistant stays off unless turned on"
        lib = _http(server, "GET", "/api/tools")[1]
        assert lib["library"] == ["201"], "the tool library is what was picked"
        sharing = json.loads((settings_file.parent / "tester" / "sharing.json").read_text())
        assert sharing["on"] is False and sharing["consent_at"], "the person's sharing choice is recorded"
        assert p.ev("__studio.getState().twin.connected") is True, "the simulator is connected, not only added"
        p.ev("__studio.app.setTab('control')")
        p.pg.wait_for_selector("[data-sec='c-mline']", timeout=8000)
        assert "Add a machine first" not in p.text("#center")
        assert "Not connected" not in p.text("[data-sec='c-mline']")
        assert p.errors == []
    finally:
        p.close()
        # the module's later tests plan with the default tool library, not the one cutter picked here
        (settings_file.parent / "toollib.json").unlink(missing_ok=True)


def _drop_text(p: Page, server: str | None = None) -> str:
    """The new-job drop zone names STEP only when the server reports STEP import (build123d, the
    `step` extra). The page's capabilities are the server's (or the mock's) answer."""
    step = p.ev("(__studio.getState().caps || {}).step_import")
    assert isinstance(step, bool), "the page has the server's STEP answer"
    if server is not None:
        code, caps = _http(server, "GET", "/api/studio/capabilities")
        assert code == 200 and caps["step_import"] is step
    return "Drop a STEP, DXF, SVG or STL file here" if step else "Drop a DXF, SVG or STL file here"


def test_no_ribbon_and_every_tab_renders(live, server):
    assert live.ev("document.querySelector('#ribbon, #wsSwitch, .wsbtn') === null")
    for tab in ("control", "machines"):
        live.ev(f"__studio.app.setTab('{tab}')")
        live.pg.wait_for_timeout(600)
        assert live.ev("__studio.getState().ws") == tab
        _no_native_controls(live)
    live.ev("__studio.app.newJob()")
    live.pg.wait_for_timeout(800)
    assert live.ev("__studio.getState().ws").startswith("job:")
    want = _drop_text(live, server)
    assert want in live.text("#center")
    if "STEP" not in want:
        assert "without STEP support" in live.text("#center"), "a copy without STEP says so"
    assert live.ev("__studio.getState().doc.setups[0].features.length") == 0, "a new job has no sample part"
    _no_native_controls(live)
    live.pg.wait_for_timeout(1000)
    assert live.errors == []


def test_tabs_new_close_reorder_and_recent(live, settings_file):
    live.pg.keyboard.press("Control+n")
    live.pg.wait_for_timeout(700)
    live.ev("__studio.app.newJob('Second')")
    live.pg.wait_for_timeout(700)
    ids = live.ev("__studio.getState().tabs.tabs.map(t => t.id)")
    assert ids[:2] == ["control", "machines"] and len(ids) == 4
    first, second = ids[2], ids[3]
    # reorder by dragging the second job tab before the first
    live.pg.locator(f"#tabRow [data-tab='{second}']").drag_to(live.pg.locator(f"#tabRow [data-tab='{first}']"))
    live.pg.wait_for_timeout(400)
    assert live.ev("__studio.getState().tabs.tabs.map(t => t.id)")[2] == second
    # an unsaved change asks; Cancel keeps the tab, Don't save closes it
    live.ev("__studio.app.editDoc('rename', d => Object.freeze({ ...d, name: 'Changed' }))")
    live.pg.keyboard.press("Control+w")
    live.pg.wait_for_selector(".modal >> text=Don't save", timeout=3000)
    live.pg.click(".modal >> text=Cancel")
    live.pg.wait_for_timeout(300)
    assert len(live.ev("__studio.getState().tabs.tabs")) == 4
    live.ev("__studio.app.editDoc('rename', d => Object.freeze({ ...d, name: 'Changed again' }))")   # autosave (1.2 s) may have taken the first
    live.pg.keyboard.press("Control+w")
    live.pg.click(".modal >> text=Don't save")
    live.pg.wait_for_timeout(500)
    assert len(live.ev("__studio.getState().tabs.tabs")) == 3
    # it is in File > Recent and comes back from there
    live.pg.click("#appMenu")
    live.pg.wait_for_selector(".pop >> text=Recent", timeout=2000)
    live.pg.click(".pop >> text=Second")
    live.pg.wait_for_timeout(800)
    assert len(live.ev("__studio.getState().tabs.tabs")) == 4
    open_jobs = json.loads(settings_file.read_text())["open_jobs"]
    assert len(open_jobs) == 2, "open tabs are kept in the settings"
    assert live.errors == []


def _abort_learn(server):
    """Learn sessions live with the sim machine's files: close one an earlier run left open."""
    _, st = _http(server, "GET", "/api/studio/settings")
    for m in st["machines"]:
        _http(server, "POST", f"/api/learn/{m['id']}/session/abort", {"reason": "test cleanup"})


def test_machines_page_ranks_tests_for_the_goals(live, server):
    _abort_learn(server)
    mid = live.ev("__studio.app.settings().machines[0].id")
    assert _http(server, "POST", f"/api/tester/plan/{mid}/dismiss", {"dismissed": False})[0] == 200  # an earlier run dismissed it
    live.ev("__studio.app.setTab('machines')")
    # a machine whose plan is not dismissed opens on its plan: ordered steps, one next, in words
    live.pg.wait_for_selector("#center .planpage", timeout=10000)
    plan = live.text("#center .planpage")
    assert "Your plan for" in plan and "policy." not in plan and "_mm" not in plan, "internal names on the plan"
    assert live.pg.locator("#center .planlist .planstep").count() >= 3
    assert live.pg.locator("#center .planlist .planstep.next").count() == 1, "one next step"
    assert live.pg.locator("#center .planstep.next button.primary").count() == 1, "the next step is the primary action"
    titles = live.ev("Array.from(document.querySelectorAll('#center .planlist .planstep b')).map(b => b.textContent)")
    read_done = _http(server, "GET", f"/api/learn/{mid}/state")[1]["tests"]["controller-settings"]["status"] == "done"
    if not read_done:   # the read every other test waits for comes first until it has run
        assert "Read the controller's settings" in live.text("#center .planlist .planstep")
    assert "Sent to OtterCNC" not in plan, "what sharing sends is in Settings, not repeated on the plan"
    live.pg.click("#browserBody .mrow.on")   # the machine in the list opens its page
    live.pg.wait_for_selector("#center:not(:has(.planpage)) .planlist", timeout=10000)
    body = live.text("#center")
    assert "your plan for aluminium" in body.lower(), "the machine page shows the same plan"
    assert live.ev("Array.from(document.querySelectorAll('#center .planlist .planstep b')).map(b => b.textContent)") == titles, "one plan, one source"
    assert "what it can do now" in body.lower() and live.pg.locator("#center .capsum .capg").count() >= 3
    assert "policy." not in body and "_mm" not in body, "internal names on the Machines page"
    live.pg.locator("#center .planstep.next button.primary").click()
    live.pg.wait_for_selector(".sa[data-flow^='learn-']", timeout=10000)
    assert live.ev("__studio.app.setup.current().flow").startswith("learn-"), "Start opens the test in the setup assistant"
    assert live.pg.locator(".sa select").count() == 0
    live.ev("__studio.app.setup.close()")
    _abort_learn(server)
    assert live.errors == []



# ---------------------------------------------------------------- a job, end to end in sim

def _new_job_with_part(p: Page):
    p.ev("__studio.app.newJob('Plate')")
    p.pg.wait_for_timeout(800)
    p.pg.click("[aria-label=Material]")   # a two-page setup assistant: the group, then the material
    _setup_page(p, "What is the stock made of?")
    assert p.ev("""(() => { const s = __studio.app.setup;
        for (const g of s.current().options) { s.choose(g); s.next();
          if ((s.current().options || []).includes('6061')) { s.choose('6061'); s.next(); return true; }
          s.back(); }
        return false; })()"""), "6061 is in one of the material groups"
    p.pg.wait_for_selector(".sa", state="detached", timeout=5000)
    p.pg.wait_for_timeout(300)
    p.pg.keyboard.press("Control+s")  # saved, so the drafted part loads without a conflict card
    p.pg.wait_for_function("!__studio.getState().tabs.tabs.find(t => t.id === __studio.getState().ws).dirty", timeout=5000)
    name = p.ev("__studio.getState().ws.slice(4)")
    p.ev(f"""__studio.app.post('/api/jobs/{name}/draft', {{ draft: {{ thickness: 6, material: '6061', outline: {{ rect: [80, 50] }},
        holes: [{{ x: 15, y: 15, dia: 6 }}, {{ x: 65, y: 15, dia: 6 }}], pockets: [{{ rect: [30, 20, 50, 35], depth: 2 }}] }} }})""")
    p.pg.wait_for_function("(__studio.getState().doc || {setups: [{features: []}]}).setups[0].features.length === 4", timeout=10000)
    return name


def _zero_mid_bed(p: Page):
    """Homed, then work zero over the middle of the bed, so a job's air cut stays inside the box."""
    _connect_and_home(p)
    _mid_bed(p)
    for _ in range(20):  # the move's executor lets go a moment after the twin reads Idle
        if _post(p, "workzero/set", {"axes": "xyz"}) == 200:
            break
        p.pg.wait_for_timeout(500)
    p.pg.wait_for_function("((__studio.getState().twin || {}).work_zero || [null]).every(v => v != null)", timeout=10000)


def _mid_bed(p: Page):
    p.ev("""(async () => {
      const post = (u, b) => fetch(u, {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(b)}).then(r => r.json());
      const pl = await post('/api/move/plan', {target: {x: -400, y: -150, z: -60}, frame: 'machine'});
      await post('/api/move/run', {plan_id: pl.plan_id || pl.id});
    })()""")
    p.pg.wait_for_function("Math.abs((__studio.getState().twin || {mpos: [0]}).mpos[0] + 400) < 0.5", timeout=60000)
    _idle(p)


def test_job_part_plan_setup_cut_check(live):
    _zero_mid_bed(live)
    _new_job_with_part(live)
    assert live.pg.locator(".partsvg .feat").count() >= 4
    # say what matters on a feature: the drafted pocket (a size that matters) becomes cosmetic
    pocket = live.ev("__studio.getState().doc.setups[0].features.find(f => f.name === 'Pocket1')")
    # +-0.05 mm, opened to twice what the machine holds: 0.11 on a Shapeoko 4 XL nobody has measured yet
    # (0.05 needs the repo's own measured machine, which this server's empty data folder does not have)
    assert pocket["matters"] == "tolerance" and pocket["intent"]["tolerance_mm"] == 0.11
    assert "Tolerance" in live.pg.locator(".frow:has-text('Pocket1') .chipbtn").inner_text()
    live.pg.click(".frow:has-text('Pocket1')")
    seg = "[role=radiogroup][aria-label='What matters']"
    live.pg.wait_for_selector(f"{seg} button[data-value=tolerance][aria-checked=true]", timeout=5000)
    live.pg.click(f"{seg} button[data-value=cosmetic]")
    live.pg.wait_for_function("__studio.getState().doc.setups[0].features.find(f => f.name === 'Pocket1').matters === 'cosmetic'", timeout=5000)
    live.pg.wait_for_selector(f"{seg} button[data-value=cosmetic][aria-checked=true]", timeout=5000)
    f = live.ev("__studio.getState().doc.setups[0].features.find(f => f.name === 'Pocket1')")
    assert f["matters"] == "cosmetic" and f["intent"]["tolerance_mm"] == 0.2
    assert live.ev("document.querySelector('.stepbox[data-step=part]').className").count("done")
    # plan three ways, a task bar with cancel, then the plan in words; the hood stays closed
    live.pg.click(".stepbox[data-step=plan]")   # the Plan step plans by itself when nothing is planned
    live.pg.wait_for_selector("#center .taskbar", timeout=5000)
    assert "Cancel" in live.text("#center .taskbar")
    live.pg.wait_for_selector(".planwords", timeout=180000)   # nothing cached in a new data folder: 32 s alone
    live.pg.wait_for_function("document.querySelectorAll('.alts .alt').length === 3", timeout=60000)
    hole1 = live.pg.locator(".planrows li:has(b:text-is('Hole1'))").inner_text()
    assert re.search(r"\d+ pass(es)?", hole1) and re.search(r"\d+ s", hole1) and "holds" in hole1, f"Hole1's row: {hole1}"
    # Watch it cut: the drawn machine follows the player over every tool, and goes back where it was on Close
    was = live.ev("__studio.app.scene.live && __studio.app.scene.live.slice()")
    live.pg.click("button:has-text('Watch it cut')")
    live.pg.wait_for_selector("[data-watch]", timeout=5000)
    live.ev("(() => { const p = __studio.app.player; p.pause(); p.seek(p.total() * 0.5); })()")
    live.pg.wait_for_timeout(400)
    at = live.ev("(() => { const w = __studio.app.workspace(__studio.getState().ws).pose(); return { pose: w, live: __studio.app.scene.live }; })()")
    assert at["pose"] and at["live"] and max(abs(a - b) for a, b in zip(at["pose"], at["live"])) < 0.01, at
    live.pg.click("[data-watch] button:has-text('Close')")
    live.pg.wait_for_timeout(500)
    back = live.ev("__studio.app.scene.live.slice()")
    assert was and max(abs(a - b) for a, b in zip(was, back)) < 0.5, (was, back)
    assert live.ev("document.querySelector('details.hood').open") is False
    # the numbers behind each line (pass depth, prediction, what set the feed) are under Plan details
    live.pg.click("details.hood > summary")
    live.pg.wait_for_selector("details.hood .plandetail li", timeout=5000)
    detail = live.text("details.hood .plandetail")
    assert re.search(r"Hole1: \d+ pass(es)? of \d+\.\d+ mm", detail), f"Hole1's passes under Plan details: {detail}"
    live.pg.click("details.hood > summary")
    live.pg.wait_for_function("!document.querySelector('details.hood').open", timeout=5000)
    assert live.ev("document.querySelector('.stepbox[data-step=plan]').className").count("done")
    # setup: the setup assistant (js/flows/job_setup.js), one decision per page, driven through
    # __studio.app.setup; its "Writing the job" page writes and loads the job, and work zero is set
    # on its zero page with that page's own buttons (the machine sits over the middle of the bed)
    # after an earlier STOP (tripped, not homed) the setup's homing page re-arms by itself (Jamie, build 38)
    live.ev("fetch('/api/motion/abort', {method: 'POST', headers: {'content-type': 'application/json'}, body: '{}'})")
    live.pg.wait_for_function("(__studio.getState().twin || {}).tripped", timeout=10000)
    live.pg.click(".stepbox[data-step=setup]")
    live.pg.click("button:has-text('Set up the machine')")
    live.pg.wait_for_selector(".sa .sa-card", timeout=10000)
    seen, zeroed = [], False
    for _ in range(240):
        snap = live.ev("__studio.app.setup.current()")
        if not snap or snap["finished"] or snap["closed"]:
            break
        if not seen or seen[-1] != snap["step"]:
            seen.append(snap["step"])
        if snap["step"] == "zero" and not zeroed:
            _mid_bed(live)   # the setup homed the machine: back over the middle, as a person jogs to the stock
            live.pg.click(".sa .sa-card button:has-text('Zero XY here')")
            live.pg.wait_for_timeout(800)
            live.pg.click(".sa .sa-card button:has-text('Zero Z here')")
            live.pg.wait_for_timeout(800)
            zeroed = True
            continue
        if snap["canContinue"]:
            live.ev("__studio.app.setup.next()")
        elif snap["options"] and snap["body"] in ("choice", "tiles") and not snap["state"].get(snap["step"]):
            live.ev(f"__studio.app.setup.choose({json.dumps(snap['options'][0])})")
        live.pg.wait_for_timeout(500)
    assert zeroed and "post" in seen and "zero" in seen, seen
    assert "homing" in seen and seen.index("homing") < seen.index("zero"), seen
    assert not live.ev("__studio.getState().twin.tripped")
    live.pg.wait_for_selector(".sa", state="detached", timeout=10000)
    live.pg.wait_for_function("(__studio.getState().jobStatus || {}).loaded", timeout=60000)
    live.pg.wait_for_function("((__studio.getState().twin || {}).work_zero || [null]).every(v => v != null)", timeout=10000)
    # cut: the runner's gates and controls
    live.pg.click(".stepbox[data-step=cut]")
    live.pg.wait_for_timeout(600)
    assert "Air cut" in live.text("#center") or "air cut" in live.text("#center")
    # the Cut step owns preview -> air: a player in the step, the same server gates as before
    assert live.pg.locator(".cutview .cutplayer .player").count() == 1
    # the preview moves the drawn machine along the path, not a dot beside a still one (Jamie, build 41), and says it is one
    was = live.ev("__studio.app.scene.live.slice()")
    live.ev("(() => { const p = __studio.app.player; p.pause(); p.seek(p.total() * 0.5); })()")
    live.pg.wait_for_timeout(400)
    at = live.ev("({ tool: __studio.app.scene.live, path: __studio.app.player.sample().p, dot: __studio.app.workspace(__studio.getState().ws).drawing().job.at })")
    assert max(abs(a - b) for a, b in zip(at["tool"], at["path"])) < 0.01 and at["dot"] is None, at
    assert live.text("#previewTag").startswith("Preview")
    assert max(abs(a - b) for a, b in zip(live.ev("__studio.getState().twin.mpos"), was)) < 0.5, "the machine itself did not move"
    live.ev("__studio.app.player.seek(0)")
    live.pg.wait_for_function("!document.getElementById('previewTag')", timeout=5000)
    assert max(abs(a - b) for a, b in zip(live.ev("__studio.app.scene.live"), was)) < 0.5, "drawn where it stands again"
    # the 3D view takes the width the person drags to it, and keeps it
    grip, wide = live.pg.locator("#centerSplit").bounding_box(), live.pg.locator("#scene").bounding_box()["width"]
    live.pg.mouse.move(grip["x"], grip["y"] + 120)
    live.pg.mouse.down()
    live.pg.mouse.move(grip["x"] - 90, grip["y"] + 120, steps=4)
    live.pg.mouse.up()
    assert live.pg.locator("#scene").bounding_box()["width"] > wide + 60
    assert any('"center"' in v for v in live.ev("Object.values(localStorage)"))
    live.ev("__studio.player.setSpeed(64); __studio.player.play()")
    live.pg.wait_for_function("(__studio.getState().jobStatus || {}).previewed", timeout=90000)
    hold = live.pg.locator(".cutview button.hold.go").first
    hold.scroll_into_view_if_needed()
    box = hold.bounding_box()
    live.pg.mouse.move(box["x"] + 10, box["y"] + box["height"] / 2)
    live.pg.mouse.down()
    live.pg.wait_for_timeout(1300)
    live.pg.mouse.up()
    live.pg.wait_for_function("((__studio.getState().jobStatus || {}).progress || {}).mode === 'air' && ['running', 'done'].includes(__studio.getState().jobStatus.progress.state)", timeout=20000)
    assert any(r.get("mode") == "air" for r in live.posts("job/run"))
    live.ev("fetch('/api/motion/abort', {method: 'POST', headers: {'content-type': 'application/json'}, body: '{}'})")
    live.pg.wait_for_timeout(800)
    live.ev("fetch('/api/rearm', {method: 'POST', headers: {'content-type': 'application/json'}, body: '{}'})")
    # check lists only the fit and tolerance features
    live.pg.click(".stepbox[data-step=check]")
    live.pg.wait_for_timeout(400)
    rows = live.ev("[...document.querySelectorAll('.checkview tr')].slice(1).map(r => r.cells[0].innerText)")
    # a drafted size defaults to Tolerance (cuts/job.md), so the outline is checked too; the pocket
    # was made cosmetic above and is not
    want = live.ev("__studio.getState().doc.setups[0].features.filter(f => ['fit', 'tolerance'].includes(f.matters)).map(f => f.name)")
    assert rows == want and "Pocket1" not in rows and {"Hole1", "Hole2"} <= set(rows), (rows, want)
    # an air cut is not a cut: Check refuses to send until the current program cut a real part
    assert "Cut the part first" in live.text(".checkview .card.warn")
    assert live.ev("document.querySelector('.checkview button.primary').getAttribute('aria-disabled')") == "true"
    assert live.errors == []


def test_part_edits_keep_every_field_undo_and_autosave(live):
    """Beginner M1/M2/M5/M6, settings 1: several fields typed in a row all land; Remove is one Undo
    away; a plate does not pick a material; a second job opens while the first has no plan; the
    job is on the server a moment after each change, so a reload keeps it."""
    live.ev("__studio.app.newJob()")
    live.pg.wait_for_timeout(800)
    live.pg.click("button:has-text('Make the plate')")
    live.pg.wait_for_function("(__studio.getState().doc || {setups: [{features: []}]}).setups[0].features.length === 1", timeout=10000)
    # a new job starts on the main material from first run (settings or tester intake): not asserted here
    first = live.ev("__studio.getState().ws")
    live.ev("__studio.app.newJob()")
    live.pg.wait_for_timeout(800)
    assert live.ev("__studio.getState().ws") != first, "a job with a part is not an untouched one"
    live.ev(f"__studio.app.setTab('{first}')")
    live.pg.wait_for_timeout(800)
    live.pg.click(".featlist button:has-text('Add')")
    live.pg.click(".menu .mi:has-text('Pocket')")
    live.pg.wait_for_selector("input[aria-label='Width']", timeout=8000)
    live.pg.fill("input[aria-label='X']", "30")
    live.pg.keyboard.press("Tab")
    live.pg.keyboard.type("12")
    live.pg.keyboard.press("Tab")
    live.pg.keyboard.type("20")
    live.pg.keyboard.press("Tab")
    pocket = "__studio.getState().doc.setups[0].features.find(f => f.kind === 'pocket')"
    live.pg.wait_for_function(f"(({pocket}) || {{}}).geometry && {pocket}.geometry.rect[2] === 50", timeout=10000)
    assert live.ev(f"{pocket}.geometry.rect.slice(0, 3)") == [30, 12, 50]
    live.pg.click("button[aria-label='Remove this feature']")
    live.pg.wait_for_function(f"!({pocket})", timeout=8000)
    assert live.ev("__studio.app.undo.canUndo()")
    live.ev("__studio.C.run('studio.edit.undo')")
    live.pg.wait_for_function(f"!!({pocket})", timeout=5000)
    live.pg.wait_for_function("!__studio.views.job.dirty()", timeout=8000)  # autosaved
    live.pg.reload()   # (the harness clears the page's storage, so the tab is picked again below)
    live.pg.wait_for_function("window.__studio && __studio.app", timeout=20000)
    assert first in live.ev("__studio.getState().tabs.tabs.map(t => t.id)"), "the job tab comes back"
    live.ev(f"__studio.app.setTab('{first}')")
    live.pg.wait_for_function("!!__studio.getState().doc", timeout=10000)
    assert live.ev(f"{pocket}.geometry.rect.slice(0, 3)") == [30, 12, 50], "the undone removal was saved"
    assert live.errors == []


def test_assistant_off_hides_guide_and_refuses_agents(live, server):
    _new_job_with_part(live)
    assert live.pg.locator("#inspector .guide").count() == 0
    code, body = _http(server, "GET", "/api/status", headers={"X-Studio-Agent": "test agent"})
    assert code == 403 and body.get("assistant") == "off"


def test_assistant_on_shows_agent_messages_and_takes_answers(live, server):
    # the assistant's one door is Settings (the app menu's own entry was a repeat: cuts/shell.md)
    live.ev("__studio.C.run('studio.view.settings')")
    live.pg.click(".modal button:has-text('AI assistant…')")
    live.pg.click(".assistant >> button:has-text('Turn on')")
    live.pg.wait_for_selector(".assistant .switchrow:has-text('Assistant access is on.')", timeout=5000)
    # the main path is Claude Code in OtterCNC's terminal; Claude Desktop is the one-click alternative
    # (never clicked here: it writes the real Claude config); the copy-paste setups and the pairing
    # token are folded under the other clients
    assert live.pg.locator(".assistant .asst-main button:has-text('Install Claude Code'), .assistant .asst-main button:has-text('Run Claude Code')").count() == 1
    assert live.pg.locator(".assistant .asst-alt button:has-text('Add to Claude Desktop')").count() == 1
    more = live.pg.locator(".assistant details.asst-more")
    assert more.count() == 1 and not live.pg.locator(".assistant .snippet").is_visible(), "the setups start folded"
    more.locator("summary:has-text('Another terminal, Cursor, VS Code and others')").click()
    live.pg.wait_for_selector(".assistant .snippet", state="visible", timeout=5000)
    snippet = live.text(".assistant .snippet")
    token = live.ev("__studio.app.settings().assistant.token")
    assert token and token in snippet and "agentapi.mcp_server" in snippet
    assert token in live.text(".assistant .token"), "the pairing token is shown beside the setups"
    assert not live.posts("assistant/install"), "nothing was added to Claude Desktop"
    live.pg.click(".assistant .mf >> text=Close")
    name = _new_job_with_part(live)
    h = {"X-Studio-Agent": "test agent"}
    assert _http(server, "POST", f"/api/guide/{name}/post", {"text": "hi"}, h)[0] == 401, "the pairing token is required"
    h["X-Studio-Token"] = token
    code, e = _http(server, "POST", f"/api/guide/{name}/post", {"text": "Close fit or clearance?", "options": ["Close fit", "Clearance"]}, h)
    assert code == 200 and e["kind"] == "question"
    live.pg.wait_for_selector(".guide button:has-text('Clearance')", timeout=8000)
    live.pg.click(".guide button:has-text('Clearance')")
    live.pg.wait_for_timeout(800)
    code, r = _http(server, "GET", f"/api/guide/{name}?since={e['id']}", headers=h)
    assert [x["text"] for x in r["entries"]] == ["Clearance"] and r["entries"][0]["answer_to"] == e["id"]
    _http(server, "POST", "/api/studio/settings", {"assistant": {"enabled": False}})


def test_gcode_file_runs_as_air_only_job(live, tmp_path):
    f = tmp_path / "square.nc"
    f.write_text("G21 G90\nG0 Z5\nG0 X0 Y0\nG1 Z-0.5 F300\nG1 X10 F600\nG1 Y10\nG0 Z5\n")
    live.ev("__studio.app.setTab('control')")
    live.pg.wait_for_timeout(500)
    with live.pg.expect_file_chooser() as fc:
        _open_gcode_picker(live)
    fc.value.set_files(str(f))
    live.pg.wait_for_function("((__studio.getState().jobStatus || {}).id || '').includes('square')", timeout=20000)
    js = live.ev("__studio.getState().jobStatus")
    assert js["dfm_ok"] is False, "imported G-code is air-cut only until a person says they checked it"
    assert "imported g-code" in js["dfm_text"].lower()
    # the file's one-off run surface opens under Work zero, with Real cut locked until it is checked
    live.pg.wait_for_selector("[data-sec='c-file']:not(.closed) .hold", timeout=5000)
    real = live.ev("[...document.querySelectorAll(\"[data-sec='c-file'] button.hold\")].find(b => /REAL/.test(b.innerText))")
    assert real is not None and live.ev("[...document.querySelectorAll(\"[data-sec='c-file'] button.hold\")].find(b => /REAL/.test(b.innerText)).disabled"), "Real cut stays locked"
    chk = live.pg.locator("[data-sec='c-file'] button", has_text="I checked this program")
    assert chk.count() == 1 and chk.is_disabled(), "a person can say it is checked, once its air cut has run"
    assert live.errors == []


def test_command_palette_opens_machines(live):
    live.pg.keyboard.press("Control+k")
    live.pg.wait_for_selector(".palette input", timeout=3000)
    live.pg.keyboard.type("go to machines")
    live.pg.wait_for_timeout(200)
    live.pg.keyboard.press("Enter")
    live.pg.wait_for_timeout(400)
    assert live.ev("__studio.getState().ws") == "machines"


def test_mock_mode_has_a_machine_and_renders_each_tab(mock):
    assert "MOCK" in mock.text("#statusbar") or "mock" in mock.text("body").lower()
    for tab, want in (("control", "Work zero"), ("machines", "What it can do now")):
        mock.ev(f"__studio.app.setTab('{tab}')")
        mock.pg.wait_for_timeout(900)
        assert want.lower() in mock.text("body").lower(), tab
        _no_native_controls(mock)
    mock.ev("__studio.app.newJob()")
    mock.pg.wait_for_timeout(800)
    want = _drop_text(mock)
    assert want in mock.text("#center")
    if "STEP" not in want:
        assert "without STEP support" in mock.text("#center"), "a copy without STEP says so"
    assert mock.errors == []


# ---------------------------------------------------------------- Control in sim (unchanged behaviour)

def _idle(p: Page, timeout: int = 30000):
    p.pg.wait_for_function("(__studio.getState().twin || {}).state === 'Idle'", timeout=timeout)


def _connect_and_home(p: Page):
    p.ev("fetch('/api/connect', {method: 'POST', headers: {'content-type': 'application/json'}, body: '{}'})")
    p.pg.wait_for_function("(__studio.getState().twin || {}).connected", timeout=15000)
    if p.ev("!!(__studio.getState().twin || {}).tripped"):  # an earlier test pressed STOP
        p.ev("fetch('/api/rearm', {method: 'POST', headers: {'content-type': 'application/json'}, body: '{}'})")
        p.pg.wait_for_function("!(__studio.getState().twin || {}).tripped", timeout=15000)
    p.ev("fetch('/api/home', {method: 'POST', headers: {'content-type': 'application/json'}, body: '{}'})")
    p.pg.wait_for_function("(__studio.getState().twin || {}).homed && ((__studio.getState().twin || {}).state === 'Idle')", timeout=60000)
    p.pg.wait_for_timeout(500)


def test_jog_pad_sends_the_right_calls(live):
    live.ev("__studio.app.setTab('control')")
    _connect_and_home(live)
    # step mode: one press = one /api/jog of the chosen distance
    live.ev("__studio.app.set({jog: 'step'})")
    live.pg.wait_for_timeout(300)
    live.pg.click("button.chip:text-is('10')")
    live.pg.click("[data-jog='X+']")
    live.pg.wait_for_timeout(500)
    jogs = live.posts("jog")
    assert jogs and jogs[-1]["axis"] == "X" and jogs[-1]["dist"] == 10
    _idle(live)
    live.pg.click("[data-jog='Y−']")
    live.pg.wait_for_timeout(500)
    assert live.posts("jog")[-1]["axis"] == "Y" and live.posts("jog")[-1]["dist"] == -10
    # continuous: hold → /api/jog/hold repeated, release → /api/jog/release
    _idle(live)
    live.ev("__studio.app.set({jog: 'continuous'})")
    live.pg.wait_for_timeout(300)
    btn = live.pg.locator("[data-jog='Z−']")
    btn.scroll_into_view_if_needed()
    box = btn.bounding_box()
    live.pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    live.pg.mouse.down()
    live.pg.wait_for_timeout(450)
    live.pg.mouse.up()
    live.pg.wait_for_timeout(400)
    holds = live.posts("jog/hold")
    assert len(holds) >= 2 and all(h["axis"] == "Z" and h["dir"] == -1 for h in holds)
    assert live.posts("jog/release"), "release not sent"
    assert live.errors == []


def test_step_jog_by_name_moves_each_axis(live):
    """D3: Step is one click on the mode switch, the arrows are named as labelled, and each step moves."""
    live.ev("__studio.app.setTab('control')")
    _connect_and_home(live)
    live.ev("__studio.app.set({jog: 'continuous'})")
    live.pg.wait_for_timeout(300)
    live.pg.get_by_role("radio", name="Step", exact=True).click()
    live.pg.wait_for_timeout(300)
    assert live.ev("__studio.getState().jog") == "step"
    live.pg.click("button.chip:text-is('1')")
    for axis in ("X", "Y", "Z"):
        _idle(live)
        live.pg.wait_for_timeout(800)  # the server settles a step before it takes the next
        before = live.ev("__studio.getState().twin.mpos")
        live.pg.get_by_role("button", name=f"{axis}\u2212", exact=True).click()
        k = "XYZ".index(axis)
        try:
            live.pg.wait_for_function(f"Math.abs(__studio.getState().twin.mpos[{k}] - ({before[k]})) > 0.5", timeout=15000)
        except Exception:
            raise AssertionError(f"{axis}: {before} -> {live.ev('__studio.getState().twin.mpos')}; jogs {live.posts('jog')[-2:]}; refusal {live.ev('document.body.innerText').count('not')}")
    _idle(live)
    assert live.errors == []


def test_hold_to_confirm_gates_a_planned_move(live):
    live.ev("__studio.app.setTab('control')")
    _connect_and_home(live)
    # a go-to plan in the middle of the bed (demos are relative to the tool, which sits at home)
    live.ev("__studio.app.workspace('control').run.requestPlan({path: '/api/move/plan', body: {target: {x: -300, y: -300, z: -20}, frame: 'machine'}, title: 'test move', source: 'goto'})")
    live.pg.wait_for_selector("button.hold:not([disabled])", timeout=15000)
    hold = live.pg.locator("button.hold:not([disabled])").first
    # C15: a go-to is drawn and confirmed; nobody has to sit through its playback first
    assert not live.ev("__studio.player.watched(__studio.getState().plan.id)")
    # a click is not a confirmation
    hold.click()
    live.pg.wait_for_timeout(600)
    assert live.posts("move/run") == []
    # holding for the full second is
    box = hold.bounding_box()
    live.pg.mouse.move(box["x"] + 10, box["y"] + box["height"] / 2)
    live.pg.mouse.down()
    live.pg.wait_for_timeout(1300)
    live.pg.mouse.up()
    live.pg.wait_for_timeout(500)
    runs = live.posts("move/run")
    assert len(runs) == 1 and runs[0].get("plan_id")
    live.ev("fetch('/api/stop', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({source: 'test'})})")
    assert live.errors == []


def _post(p: Page, path: str, body: dict | None = None):
    return p.ev(f"fetch('/api/{path}', {{method: 'POST', headers: {{'content-type': 'application/json'}}, body: JSON.stringify({json.dumps(body or {})})}}).then(r => r.status)")


def test_jog_before_connect_refuses_loudly(live):
    live.ev("__studio.app.setTab('control')")
    _post(live, "disconnect")
    live.pg.wait_for_function("!(__studio.getState().twin || {}).connected", timeout=15000)
    live.ev("__studio.app.set({jog: 'step'})")
    live.pg.wait_for_timeout(400)
    live.pg.click("[data-jog='X+']")
    live.pg.wait_for_timeout(500)
    assert live.posts("jog") == [], "a jog was sent while not connected"
    assert "not connected" in live.ev("document.body.innerText").lower()


def test_jog_speed_is_typed_and_capped_by_the_server_limits(live):
    """Jamie, build 38: one number entry instead of speed chips. Too fast is brought to the cap;
    empty shows the range and jogs nothing."""
    live.ev("__studio.app.setTab('control')")
    _connect_and_home(live)
    cap = live.ev("__studio.getState().twin.limits.jog_feed_xy")
    live.ev("__studio.app.set({jog: 'continuous'})")
    live.pg.wait_for_timeout(400)
    box = live.pg.locator("#inspector input[aria-label='Jog speed']")
    box.fill("99999")
    box.press("Tab")
    live.pg.wait_for_timeout(400)
    assert float(box.input_value()) <= cap
    box.fill("450")
    box.press("Tab")
    live.pg.wait_for_timeout(400)
    b = live.pg.locator("[data-jog='X\u2212']").bounding_box()
    live.pg.mouse.move(b["x"] + 10, b["y"] + 10)
    live.pg.mouse.down()
    live.pg.wait_for_timeout(450)
    live.pg.mouse.up()
    live.pg.wait_for_timeout(300)
    assert live.posts("jog/hold")[-1]["feed"] == 450
    _idle(live)
    n = len(live.posts("jog/hold"))
    box.fill("")
    box.press("Tab")
    live.pg.wait_for_timeout(400)
    assert " to " in box.get_attribute("placeholder")
    live.pg.click("[data-jog='X\u2212']", force=True)
    live.pg.wait_for_timeout(400)
    assert len(live.posts("jog/hold")) == n, "an empty speed never jogs"
    box.fill("1000")
    box.press("Tab")
    live.ev("__studio.app.set({jog: 'step'})")
    live.pg.wait_for_timeout(400)
    assert "50" not in [t.strip() for t in live.ev("document.getElementById('inspector').innerText").split()], "a 50 mm step chip the server would clamp"
    assert live.errors == []


def test_preview_skipped_to_the_end_does_not_unlock_run(live):
    live.ev("__studio.app.setTab('control')")
    _connect_and_home(live)
    # a demo or a job must be watched; a plain go-to needs only its drawn path and a hold (C15)
    live.ev("__studio.app.workspace('control').run.requestPlan({path: '/api/move/plan', body: {target: {x: -300, y: -200, z: -20}, frame: 'machine'}, title: 'skip test', source: 'demo'})")
    live.pg.wait_for_function("(__studio.getState().plan || {}).ok", timeout=15000)
    live.pg.wait_for_timeout(500)
    live.ev("__studio.player.pause(); __studio.player.seek(1e9)")  # End / scrub to the end
    live.pg.wait_for_timeout(600)
    assert not live.ev("__studio.player.watched(__studio.getState().plan.id)")
    assert live.ev("document.querySelector('#inspector button.hold').disabled")
    live.ev("__studio.app.workspace('control').run.clearPlan()")


def test_mdi_refuses_with_the_reason_and_plans_a_move(live):
    live.ev("__studio.app.setTab('control')")
    _connect_and_home(live)
    live.pg.click("#dockTabs >> text=Console")
    live.pg.wait_for_timeout(300)
    inp = live.pg.locator("input.mdi")
    inp.fill("M3 S10000")
    inp.press("Enter")
    live.pg.wait_for_function("document.querySelector('.mdilog') && document.querySelector('.mdilog').innerText.includes('spindle')", timeout=5000)
    assert live.posts("move/run") == []
    inp.fill("G53 G1 X-300 Y-200 Z-20 F1500")
    inp.press("Enter")
    live.pg.wait_for_function("(__studio.getState().plan || {}).ok", timeout=15000)
    assert live.ev("__studio.getState().plan.title").startswith("MDI")
    assert live.posts("mdi/plan")[-1]["line"].startswith("G53")
    live.ev("__studio.app.workspace('control').run.clearPlan()")


def test_demo_placement_refuses_near_home_with_a_fix(live):
    live.ev("__studio.app.setTab('control')")
    _connect_and_home(live)
    live.ev("__studio.app.workspace('control').demo('square')")
    live.pg.wait_for_selector("[data-sec=demo]", timeout=5000)
    cx = live.pg.locator("[data-sec=demo] input[aria-label='Centre X (machine)']")
    cx.fill("-5")
    cx.press("Enter")
    live.pg.click("#viewport", position={"x": 20, "y": 300})
    live.pg.wait_for_timeout(400)
    assert "near home" in live.ev("document.querySelector('[data-sec=demo]').innerText")
    n = len(live.posts("demo/plan"))
    live.pg.click("[data-sec=demo] button:has-text('Preview')", force=True)
    live.pg.wait_for_timeout(300)
    assert len(live.posts("demo/plan")) == n, "a demo that leaves the box was sent"
    live.pg.click("[data-sec=demo] button:has-text('Move it inside')")
    live.pg.wait_for_timeout(300)
    assert "fits inside" in live.ev("document.querySelector('[data-sec=demo]').innerText")


def test_control_is_for_moving_not_for_saved_jobs(live, server):
    """STUDIO-FLOW: no Jobs node, no Tests pane, no saved-job Run section or Air/Real/Load buttons in Control."""
    live.ev("__studio.app.setTab('control')")
    live.pg.wait_for_timeout(800)
    assert live.ev("document.querySelector('#browserBody [data-id=\"jobs\"], #browserBody [data-node=\"jobs\"]')") is None
    assert "Jobs" not in [t.strip() for t in live.ev("[...document.querySelectorAll('#browserBody .tree [role=treeitem]')].map(e => e.innerText.split('\\n')[0])")]
    assert live.ev("[...document.querySelectorAll('#dockTabs button, #dockTabs [role=tab]')].some(b => /^\\s*Tests\\s*$/.test(b.innerText))") is False
    assert live.ev("document.querySelector('[data-sec=\"c-run\"]')") is None
    assert live.ev("document.querySelector('#toolbar [data-cmd]')") is None, "Control has no ribbon"
    secs = live.ev("[...document.querySelectorAll('#inspector > [data-sec]')].map(e => e.dataset.sec)")
    assert secs[:2] == ["c-mline", "c-jog"] and secs.index("c-zero") < secs.index("c-file"), secs
    assert "c-pos" not in secs and "c-details" not in secs, "positions live in the view and the palette (cuts/shell.md)"
    if not live.ev("((__studio.getState().jobStatus || {}).id || '').split('/').length === 2"):
        assert live.ev("__studio.C.why('studio.control.resume')")  # resume belongs to a file run or a job's Cut step


def _open_gcode_picker(p: Page):
    """the one-off run surface: the collapsed G-code file section, then its picker button"""
    p.ev("__studio.app.setTab('control')")
    if p.ev("!!document.querySelector(\"[data-sec='c-file'].closed\")"):
        p.pg.click("[data-sec='c-file'] .sh")
    p.pg.click("[data-sec='c-file'] .sb2 button:has-text('G-code file…')")


LAYOUT_CHECK = (Path(__file__).parent / "studio_layoutcheck.js").read_text()


def _layout_ok(p: Page, where: str):
    r = p.ev(LAYOUT_CHECK)
    assert r["cut"] == [] and r["over"] == [], (where, r)


def test_control_and_machines_fit_without_overlap(live, tmp_path):
    """Owner's taste: every visible button's text fits, and no two controls overlap, at both sizes."""
    live.pg.wait_for_function("!document.querySelector('.agenttag:not([hidden])')", timeout=60000)  # an earlier test's agent: its one line is cut short on purpose
    for w, h in ((1280, 760), (1600, 1000)):
        live.pg.set_viewport_size({"width": w, "height": h})
        live.ev("__studio.app.setTab('control')")
        live.pg.wait_for_timeout(700)
        _layout_ok(live, f"control {w}")
        live.ev("__studio.app.setTab('machines')")
        live.pg.wait_for_timeout(1200)
        _layout_ok(live, f"machines {w}")
    live.ev("__studio.app.setTab('control')")
    _connect_and_home(live)
    live.pg.wait_for_timeout(600)
    _layout_ok(live, "control homed 1600")
    assert live.errors == []


def _jog_arrows_reachable(p: Page):
    for d in ("X+", "X\u2212", "Y+", "Y\u2212", "Z+", "Z\u2212"):
        b = p.pg.get_by_role("button", name=d, exact=True)
        box = b.bounding_box()
        assert box, d
        assert box["x"] >= 0 and box["y"] >= 0 and box["x"] + box["width"] <= 1280 and box["y"] + box["height"] <= 760, (d, box)
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        assert p.ev(f"(() => {{ const e = document.elementFromPoint({cx}, {cy}); return !!(e && e.closest('[data-jog]') && e.closest('[data-jog]').getAttribute('aria-label') === '{d}'); }})()"), f"{d} is covered"


def test_jog_is_first_and_unobstructed_at_1280(live, tmp_path):
    live.pg.set_viewport_size({"width": 1280, "height": 760})
    live.ev("__studio.app.setTab('control')")
    _connect_and_home(live)
    live.ev("__studio.app.set({jog: 'step'})")
    live.pg.wait_for_timeout(600)
    _jog_arrows_reachable(live)
    f = tmp_path / "oneoff.nc"
    f.write_text("G21 G90\nG0 Z5\nG0 X0 Y0\nG1 Z-0.5 F300\nG1 X10 F600\nG0 Z5\n")
    with live.pg.expect_file_chooser() as fc:
        _open_gcode_picker(live)
    fc.value.set_files(str(f))
    live.pg.wait_for_function("((__studio.getState().jobStatus || {}).id || '').includes('oneoff')", timeout=20000)
    live.pg.wait_for_timeout(800)
    live.ev("document.getElementById('inspector').scrollTop = 0")
    _jog_arrows_reachable(live)
    live.pg.set_viewport_size({"width": 1600, "height": 1000})


def test_shortcut_sheet_and_escape(mock):
    # nothing can move (mock machine idle), so Esc cancels instead of stopping
    assert not mock.ev("(__studio.getState().twin || {}).busy")
    mock.pg.keyboard.press("Shift+?")
    mock.pg.wait_for_selector(".sheetpop", timeout=3000)
    mock.pg.keyboard.press("Escape")
    mock.pg.wait_for_timeout(200)
    assert mock.pg.locator(".sheetpop").count() == 0




def test_escape_is_stop_while_moving(live):
    live.ev("__studio.app.setTab('control')")
    _connect_and_home(live)
    # hold a continuous jog on the pad; Esc while it moves must be STOP, not cancel
    live.ev("__studio.app.set({jog: 'continuous'})")
    live.pg.wait_for_timeout(300)
    pad = live.pg.locator("[data-jog='X−']")
    pad.scroll_into_view_if_needed()
    box = pad.bounding_box()
    live.pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    live.pg.mouse.down()
    live.pg.wait_for_function("(__studio.getState().twin || {}).state === 'Jog'", timeout=5000)
    live.pg.keyboard.press("Escape")
    live.pg.wait_for_timeout(400)
    live.pg.mouse.up()
    stops = live.posts("stop")
    assert stops and "Esc" in stops[-1].get("source", "")
    live.ev("fetch('/api/rearm', {method: 'POST', headers: {'content-type': 'application/json'}, body: '{}'})")




def test_mock_approval_card(mock):
    mock.pg.wait_for_selector("button.apv", timeout=8000)
    mock.pg.click("button.apv")
    mock.pg.wait_for_selector(".apvcard", timeout=3000)
    card = mock.ev("document.querySelector('.apvcard').innerText")
    assert "Hold to approve" in card and "Deny" in card




def test_studio_js_logic():
    node = shutil.which("node")
    tests = TOOLS / "studio" / "test"
    if node is None or not any(tests.glob("*.test.mjs")):
        pytest.skip("node or studio logic tests not present")
    r = subprocess.run([node, "--test", *map(str, tests.glob("*.test.mjs"))], capture_output=True, text=True, timeout=60)
    bad = [b[:1500] for b in re.split(r"(?m)^(?=(?:not )?ok )", r.stdout) if b.startswith("not ok")]
    assert r.returncode == 0, "\n".join(bad) or r.stdout[-3000:] + r.stderr[-2000:]




def test_keep_out_zone_added_and_removed_in_control(live):
    """Control > Keep-out: a zone typed from two corners appears, draws, and goes away again."""
    live.ev("__studio.app.setTab('control')")
    live.pg.wait_for_timeout(600)
    if live.ev("!!document.querySelector(\"[data-sec='c-zones'].closed\")"):
        live.pg.click("[data-sec='c-zones'] .sh")
    live.pg.click("[data-sec='c-zones'] button:has-text('Add zone')")
    live.pg.fill(".modal input[aria-label='Zone name']", "Vise")
    for lab, v in (("Corner 1 X", "-400"), ("Corner 1 Y", "-200"), ("Corner 2 X", "-300"), ("Corner 2 Y", "-100")):
        f = live.pg.locator(f".modal input[aria-label='{lab}']")
        f.fill(v)
        f.press("Tab")  # Enter would press the dialog's OK
    live.pg.click(".modal .mf .btn.primary")
    live.pg.wait_for_selector("[data-sec='c-zones'] .zrow:has-text('Vise')", timeout=10000)
    mid = live.ev("__studio.app.settings().active_machine")
    z = live.ev(f"fetch('/api/studio/machines/{mid}/rules').then(r => r.json()).then(d => d.keep_out.find(z => z.name === 'Vise'))")
    assert z["x"] == [-400, -300] and z["y"] == [-200, -100] and z["z"] is None, z
    live.pg.click("[data-sec='c-zones'] button[aria-label='Remove Vise']")
    live.pg.wait_for_selector("[data-sec='c-zones'] .zrow:has-text('Vise')", state="detached", timeout=10000)
    assert live.errors == []


# ---------------------------------------------------------------- the terminal and the assistant on screen

def _screen(p: Page) -> str:
    return p.ev("(document.querySelector('.termscreen .xterm-rows') || {innerText: ''}).innerText")


def test_terminal_runs_a_command_then_installs_and_runs_claude_stand_ins(live, server, settings_file):
    """Control > Terminal: a real shell (typed into through xterm), Install Claude Code runs the
    installer (a stand-in here) visibly, the button turns into Run Claude Code, which starts the
    stand-in in OtterCNC's folder with its .mcp.json; while it runs, the buttons type nothing."""
    (settings_file.parent / "bin" / "claude").unlink(missing_ok=True)
    live.ev("__studio.app.setTab('control')")
    live.ev("__studio.app.openTerminal()")
    live.pg.wait_for_selector(".termbar:has-text('Ready')", timeout=10000)
    live.pg.click(".termscreen")
    live.pg.keyboard.type("echo OTTER-$((6*7))\n")
    live.pg.wait_for_function("(document.querySelector('.termscreen .xterm-rows') || {}).innerText.includes('OTTER-42')", timeout=8000)
    live.pg.click(".termbar button:has-text('Install Claude Code')")
    live.pg.wait_for_function("document.querySelector('.termscreen .xterm-rows').innerText.includes('INSTALL-DONE-42')", timeout=10000)
    live.pg.wait_for_selector(".termbar button:has-text('Run Claude Code')", timeout=8000)
    live.pg.click(".termbar button:has-text('Run Claude Code')")
    live.pg.wait_for_function("document.querySelector('.termscreen .xterm-rows').innerText.includes('CLAUDE-STANDIN in')", timeout=10000)
    folder = settings_file.parent / "assistant"
    assert str(folder) in _screen(live).replace('\n', '')   # the narrow right column wraps the path
    mcp = json.loads((folder / ".mcp.json").read_text())["mcpServers"]["ottercnc"]
    assert mcp["env"]["STUDIO_AGENT"] == "Claude Code" and mcp["env"].get("STUDIO_TOKEN")
    live.pg.wait_for_selector(".termbar:has-text('Running')", timeout=8000)
    code, out = _http(server, "POST", "/api/terminal/run", {"what": "install"})
    assert code == 409, "a running program is never typed into"
    # Reconnect keeps the shell and replays what it showed
    live.ev("__studio.app.terminal.reconnect()")
    live.pg.wait_for_function("document.querySelector('.termscreen .xterm-rows').innerText.includes('CLAUDE-STANDIN in')", timeout=10000)
    assert _http(server, "POST", "/api/terminal/restart", {})[0] == 200
    _http(server, "POST", "/api/studio/settings", {"assistant": {"enabled": False}})
    assert live.errors == []


def _agent(server) -> dict:
    _http(server, "POST", "/api/studio/settings", {"assistant": {"enabled": True}})
    token = _http(server, "GET", "/api/assistant")[1]["token"]
    return {"X-Studio-Agent": "Claude Code", "X-Studio-Token": token}


def test_page_follows_the_assistant_and_not_when_follow_is_off(live, server):
    name = _new_job_with_part(live)
    h = _agent(server)
    live.ev("__studio.app.setTab('control')")
    live.pg.wait_for_timeout(500)
    # Follow on (the default): the page opens the job, the Part step and the feature the assistant edits
    code, out = _http(server, "POST", f"/api/jobs/{name}/features", {"op": "add", "kind": "hole", "x": 40, "y": 30, "dia": 5, "depth": 3},
                      {**h, "X-Studio-Tool": "studio_edit_feature"})
    assert code == 200, out
    fid = out["feature"]["id"]
    live.pg.wait_for_function(f"__studio.getState().ws === 'job:{name}'", timeout=5000)
    live.pg.wait_for_selector(".agenttag:has-text('Claude is working: Editing a feature')", timeout=5000)
    live.pg.wait_for_function(f"(document.querySelector('#center .partside input[aria-label]') || {{}}).value === {json.dumps(out['feature']['name'])}", timeout=8000)
    assert live.ev("document.querySelector('.agfollow').getAttribute('aria-pressed')") == "true"
    # a planned move: Control, the path drawn
    code, _ = _http(server, "POST", "/api/move/plan", {"target": {"x": -300, "y": -200}, "frame": "machine"}, {**h, "X-Studio-Tool": "studio_plan_move"})
    live.pg.wait_for_function("__studio.getState().ws === 'control'", timeout=5000)
    # Follow off: the page stays; the tag still says what the assistant does, and a click goes there
    live.pg.click(".agfollow")
    live.pg.wait_for_function("__studio.app.settings().assistant.follow === false", timeout=5000)
    assert _http(server, "GET", "/api/studio/settings")[1]["assistant"]["follow"] is False, "remembered in the settings"
    code, out = _http(server, "POST", f"/api/jobs/{name}/features", {"op": "update", "id": fid, "depth": 4}, {**h, "X-Studio-Tool": "studio_edit_feature"})
    assert code == 200, out
    live.pg.wait_for_timeout(1500)
    assert live.ev("__studio.getState().ws") == "control", "Follow off: the page did not move"
    assert "Editing a feature" in live.text(".agenttag")
    live.pg.click(".agenttag .agtext")
    live.pg.wait_for_function(f"__studio.getState().ws === 'job:{name}'", timeout=5000)
    _http(server, "POST", "/api/studio/settings", {"assistant": {"follow": True, "enabled": False}})
    assert live.errors == []


def test_follow_never_takes_a_field_being_typed_in(live, server):
    name = _new_job_with_part(live)
    h = _agent(server)
    f = live.pg.locator("#center input[aria-label]").first
    f.click()
    live.pg.keyboard.type("Plate two", delay=60)
    _http(server, "POST", "/api/move/plan", {"target": {"x": -300, "y": -200}, "frame": "machine"}, {**h, "X-Studio-Tool": "studio_plan_move"})
    live.pg.wait_for_timeout(500)
    assert live.ev("__studio.getState().ws") == f"job:{name}" and live.ev("document.activeElement.tagName") == "INPUT"
    live.pg.wait_for_function("__studio.getState().ws === 'control'", timeout=6000)   # after the person paused
    _http(server, "POST", "/api/studio/settings", {"assistant": {"enabled": False}})


# ---------------------------------------------------------------- Jamie's build 38 notes

def test_machine_card_menu_renames_and_the_switcher_adds(live, server):
    """Right-click on a machine card and its ... button give one menu; Rename keeps the machine; the
    title bar's machine list ends with Add a machine."""
    live.ev("__studio.app.setTab('machines')")
    live.pg.wait_for_selector(".mrow", timeout=8000)
    before = _http(server, "GET", "/api/studio/settings")[1]["machines"]
    live.pg.click(".mrow >> nth=0", button="right")
    live.pg.wait_for_selector(".pop.menu", timeout=3000)
    assert [t for t in live.text(".pop.menu").splitlines() if t.strip()] == ["Use in Control", "Rename…", "Export profile", "Remove…"]
    live.pg.click(".pop.menu .mi:has-text('Rename')")
    live.pg.fill(".modal input[aria-label='Name']", "Garage router")
    live.pg.click(".modal button:has-text('Rename')")
    live.pg.wait_for_selector(".mrow:has-text('Garage router')", timeout=5000)
    after = _http(server, "GET", "/api/studio/settings")[1]["machines"]
    assert after == [{**before[0], "name": "Garage router"}, *before[1:]], "only the name changed"
    assert "Garage router" in live.text(".mpage h2") and "Garage router" in live.text("#machineSwitch")
    live.pg.click("#machineSwitch .picker")
    live.pg.click(".pickpop button:has-text('Add a machine')")
    _setup_page(live, "What machine do you have?")
    live.ev("__studio.app.setup.close && __studio.app.setup.close()")
    _http(server, "POST", "/api/studio/settings", {"machines": before})


SVG = "<svg xmlns='http://www.w3.org/2000/svg' width='60mm' height='40mm' viewBox='0 0 60 40'><rect x='0' y='0' width='60' height='40'/></svg>"


def test_files_dropped_on_the_window_each_get_a_job(live):
    """Two files at once make two jobs, and a drop on a job that has a part leaves that part alone."""
    _new_job_with_part(live)
    n = len(live.ev("__studio.getState().tabs.tabs"))
    live.ev("""(svg => { const d = new DataTransfer();
      for (const n of ['one.svg', 'two.svg']) d.items.add(new File([svg], n, { type: 'image/svg+xml' }));
      document.querySelector('#center').dispatchEvent(new DragEvent('drop', { dataTransfer: d, bubbles: true, cancelable: true })); })(%s)""" % json.dumps(SVG))
    for name in ("one", "two"):
        live.pg.wait_for_selector(f".modal:has-text('How thick is {name}.svg')", timeout=15000)
        live.pg.click(".modal button:has-text('Import')")
    live.pg.wait_for_function("(__studio.getState().doc || {}).name === 'two' && __studio.getState().doc.setups[0].features.length > 0", timeout=20000)
    tabs = live.ev("__studio.getState().tabs.tabs.map(t => t.title)")
    assert len(tabs) == n + 2 and tabs[-3:] == ["Plate", "one", "two"], tabs
    live.ev("__studio.app.setTab(__studio.getState().tabs.tabs.slice(-2)[0].id)")
    live.pg.wait_for_function("(__studio.getState().doc || {}).name === 'one' && __studio.getState().doc.setups[0].features.length > 0", timeout=8000)
    live.ev("__studio.app.setTab(__studio.getState().tabs.tabs.slice(-3)[0].id)")
    live.pg.wait_for_function("(__studio.getState().doc || {}).name === 'Plate' && __studio.getState().doc.setups[0].features.length === 4", timeout=8000)
    assert live.errors == []


def test_tools_and_gauges_one_page(live):
    """Cutters and gauges are one page (Jamie, build 38): change a number, then add a cutter one question at a time."""
    tools = "fetch('/api/tools').then(r => r.json()).then(d => d.tools)"
    live.ev("__studio.app.setTab('machines')")
    live.pg.wait_for_timeout(500)
    live.ev("__studio.app.views.machines.showTools()")
    live.pg.click("[data-tool='201']")
    live.pg.fill(".modal input[aria-label='Stick-out']", "22")
    live.pg.keyboard.press("Enter")
    live.pg.wait_for_selector(".modal", state="detached", timeout=5000)
    assert live.ev(f"{tools}.then(t => t.find(x => x.key === '201').stickout_mm)") == 22
    n = live.ev(f"{tools}.then(t => t.filter(x => x.in_library).length)")
    live.pg.click("[data-tool='new']")
    for title, pick in (("What kind of cutter is it?", "Flat end mill"), ("Is it one of these?", "A different one"),
                        ("What is its cutting diameter?", "8 mm"), ("How many flutes?", "2")):
        _setup_page(live, title)
        live.pg.click(f".sa .sa-tile:has-text('{pick}'), .sa .sa-row:has-text('{pick}')")
        _setup_continue(live)
    _setup_page(live, "How long are the cutting edges?")
    live.pg.fill(".sa-input", "20")
    _setup_continue(live)
    live.pg.click(".sa .sa-row:has-text('Carbide')")
    _setup_continue(live)
    _setup_page(live, "8 mm flat end mill")
    live.pg.click(".sa-next:has-text('Add it')")
    live.pg.wait_for_selector(".sa", state="detached", timeout=5000)
    live.pg.wait_for_selector(".tcard:has-text('8 mm flat end mill')", timeout=5000)
    new = live.ev(f"{tools}.then(t => t.filter(x => x.in_library).find(x => x.dia_mm === 8))")
    assert new and new["flute_len_mm"] == 20 and new["flutes"] == 2
    assert live.ev(f"{tools}.then(t => t.filter(x => x.in_library).length)") == n + 1


def test_an_assistant_that_connects_the_simulator_unlocks_control(browser, server, settings_file):
    """Nobody added a machine: planning says so on the page, and when an assistant connects the simulator
    the page follows (Control stayed on 'Add a machine first' while the machine moved; real-Claude gate, 2026-12-30)."""
    _fresh(settings_file)
    assert _http(server, "POST", "/api/studio/settings", {"first_run_done": True, "assistant": {"enabled": True, "require_token": False}})[0] == 200
    p = Page(browser, f"{server}/studio/")
    try:
        p.ev("__studio.app.newJob('Plate')")
        p.pg.wait_for_function("__studio.getState().doc && __studio.getState().doc.setups", timeout=8000)
        p.pg.click("button:has-text('Make the plate')")
        p.pg.wait_for_timeout(1200)
        p.ev("__studio.app.saveSettings({material: '6061'})")
        if p.pg.locator("button:has-text('Plan it'):not([disabled])").count():
            p.pg.click("button:has-text('Plan it')")
            p.pg.wait_for_selector("text=Add a machine first", timeout=5000)
        p.ev("__studio.app.setTab('control')")
        p.pg.wait_for_selector("text=Add a machine first", timeout=5000)
        assert _http(server, "POST", "/api/connect", {}, headers={"X-Studio-Agent": "Claude Code"})[0] == 200
        p.pg.wait_for_selector("text=Add a machine first", timeout=8000, state="detached")
        p.pg.wait_for_selector("button:has-text('Zero XY here')", timeout=5000)
        assert p.errors == []
    finally:
        p.close()
        _set_up(server, settings_file)


def test_control_is_not_drawn_again_under_the_persons_hand(live):
    """The page asks for a machine only while it has none: it used to enter Control again 2 s after every load."""
    live.ev("__studio.app.setTab('control')")
    live.pg.wait_for_selector("[data-sec='c-jog']", state="attached", timeout=5000)
    live.ev("document.querySelector(\"[data-sec='c-jog']\").dataset.same = '1'")
    live.pg.wait_for_timeout(3000)
    assert live.ev("document.querySelector(\"[data-sec='c-jog']\").dataset.same") == "1"


# ---------------------------------------------------------------- a job drafted while its tab is opening
def _agent_draft(server: str, job: str) -> dict:
    return _json_req(server, "POST", f"/api/jobs/{job}/draft", {"new": True, "draft": {
        "thickness": 3, "material": "6061", "outline": {"rect": [40, 40]}, "holes": [{"x": 20, "y": 20, "dia": 8}]}})


def _json_req(server: str, method: str, path: str, body=None) -> dict:
    """The server's own answer, past the page (whose saves are what is under test)."""
    import urllib.request
    name, _, value = _ui_cookie(server).partition("=")
    r = urllib.request.Request(server + path, None if body is None else json.dumps(body).encode(), method=method,
                               headers={"Content-Type": "application/json", "Origin": server, "Cookie": f"{name}={value}"})
    with urllib.request.urlopen(r, timeout=20) as f:
        return json.loads(f.read())


def _kinds(server: str, job: str) -> list[str]:
    d = _json_req(server, "GET", f"/api/cam/docs/{job}")["doc"]
    return [f["kind"] for s in d["setups"] for f in s["features"]]


def test_a_tab_opened_before_its_job_exists_never_saves_over_the_assistants_part(live, server):
    live.ev("__studio.app.openJob('late-part', 'late-part')")   # the page follows the assistant's call, before the job is saved
    live.pg.wait_for_function("__studio.getState().ws === 'job:late-part'", timeout=8000)
    live.pg.wait_for_timeout(500)
    _agent_draft(server, "late-part")
    assert _kinds(server, "late-part") == ["profile", "hole"]
    live.ev("__studio.app.editDoc('note', d => Object.freeze({ ...d, job: { ...d.job, quantity: 2 } }))")
    live.pg.wait_for_timeout(2500)   # past the autosave
    live.ev("__studio.app.views.job.save()")
    live.pg.wait_for_timeout(800)
    assert _kinds(server, "late-part") == ["profile", "hole"]
    n = live.ev("__studio.getState().doc.setups.flatMap(s => s.features).length")
    assert n == 2, "and the page shows the part"


def test_a_new_job_never_takes_a_saved_jobs_name(live, server):
    live.ev("__studio.app.newJob('Mine')")
    live.pg.wait_for_timeout(900)
    first = live.ev("__studio.getState().ws").split(":", 1)[1]
    live.ev("__studio.app.closeTab(__studio.getState().ws)")
    live.pg.wait_for_timeout(500)
    _json_req(server, "POST", f"/api/jobs/{first}/draft", {"draft": {"thickness": 3, "material": "6061", "outline": {"rect": [40, 40]}}})
    live.ev("__studio.app.saveSettings({ recent_jobs: [] })")   # long enough ago to have left File > Recent
    live.pg.wait_for_timeout(500)
    live.ev("__studio.app.newJob('Another')")
    live.pg.wait_for_timeout(900)
    assert live.ev("__studio.getState().ws") != f"job:{first}"
    assert _kinds(server, first) == ["profile"]
