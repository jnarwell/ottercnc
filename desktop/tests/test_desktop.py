"""Desktop app logic without a window: data root, settings, file routing, menus, the embedded
server and its quit rule (STOP when anything is in progress)."""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

DESK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESK))

from studio_desktop import fileopen, menus, paths  # noqa: E402

REPO = DESK.parent


# ---------------------------------------------------------------- paths and settings
def test_settings_default_to_the_simulator(tmp_path):
    s = paths.Settings.load(tmp_path)
    assert s.machine == "simulator" and not s.first_run_done


def test_settings_roundtrip_and_bad_values(tmp_path):
    paths.Settings(machine="usb", first_run_done=True).save(tmp_path)
    assert paths.Settings.load(tmp_path).machine == "usb"
    (tmp_path / "settings.json").write_text(json.dumps({"machine": "laser", "portd_idle_close_s": -5}))
    s = paths.Settings.load(tmp_path)
    assert s.machine == "simulator" and s.portd_idle_close_s == 600.0
    (tmp_path / "settings.json").write_text("not json")
    assert paths.Settings.load(tmp_path) == paths.Settings()


def test_prepare_data_root_seeds_once_and_never_overwrites(tmp_path):
    seed = tmp_path / "seed"
    (seed / "machines" / "m1").mkdir(parents=True)
    (seed / "machines" / "m1" / "profile.json").write_text("{}")
    (seed / "positions.json").write_text('{"seed": 1}')
    root = tmp_path / "data"
    assert sorted(paths.prepare_data_root(root, seed)) == ["machines", "positions.json"]
    for d in paths.DATA_DIRS:
        assert (root / d).is_dir()
    (root / "positions.json").write_text('{"mine": 1}')
    assert paths.prepare_data_root(root, seed) == []
    assert json.loads((root / "positions.json").read_text()) == {"mine": 1}


def test_server_argv_per_machine():
    sim = paths.server_argv(paths.Settings(machine="simulator"))
    assert "--sim" in sim and "--portd" not in sim and sim[:2] == ["--port", "0"]
    assert "--portd" in paths.server_argv(paths.Settings(machine="simulator"), portd=True)
    usb = paths.server_argv(paths.Settings(machine="usb"))
    assert "--sim" not in usb and "--real-port-ok" in usb and "--portd" in usb
    assert "--portd-idle-close" in usb
    assert "--portd" not in paths.server_argv(paths.Settings(machine="usb", portd=False))


# ---------------------------------------------------------------- files from Finder
def test_kind_of():
    k = fileopen.kind_of
    assert k(Path("a.SVG")) == "design" and k(Path("b.dxf")) == "design"
    assert k(Path("c.nc")) == "job" and k(Path("d.gcode")) == "job" and k(Path("e.tap")) == "job"
    assert k(Path("f.studio")) == "doc" and k(Path("g.studio.json")) == "doc"
    assert k(Path("h.json")) is None and k(Path("i.stl")) is None


def test_gcode_becomes_an_unchecked_job_folder(tmp_path):
    src = tmp_path / "My Part (v2).nc"
    src.write_text("G21\nG0 X1 Y1\n")
    jobs = tmp_path / "jobs"
    o = fileopen.open_path(src, jobs, prefix="sim-")
    assert o.kind == "job" and re.fullmatch(r"sim-\d{4}-\d{2}-\d{2}/my-part-v2", o.job_id)
    d = jobs / o.job_id
    assert (d / "job.nc").read_text() == src.read_text()
    assert not (d / "dfm.txt").read_text().splitlines()[0].rstrip().endswith(": OK")
    assert json.loads((d / "job.json").read_text())["dfm_ok"] is False
    assert fileopen.open_path(src, jobs, prefix="sim-").job_id.endswith("my-part-v2-2")


def test_gcode_listed_by_the_runner_and_never_dfm_ok(tmp_path):
    sys.path.insert(0, str(REPO / "tools"))
    from jobrun import list_jobs
    src = tmp_path / "x.gcode"
    src.write_text("G21\nG0 X1\n")
    jobs = tmp_path / "jobs"
    jid = fileopen.import_gcode(src, jobs)
    rows = {r["id"]: r for r in list_jobs(jobs)}
    assert jid in rows and rows[jid]["dfm_ok"] is False


def test_refusals(tmp_path):
    for name, text, why in [("a.stl", "x", "opens"), ("b.nc", "  \n", "empty"),
                            ("c.studio", "{bad", "bad JSON"), ("d.studio", '{"x": 1}', "no setups")]:
        p = tmp_path / name
        p.write_text(text)
        with pytest.raises(fileopen.OpenRefused, match=why):
            fileopen.open_path(p, tmp_path / "jobs")
    with pytest.raises(fileopen.OpenRefused, match="cannot read"):
        fileopen.open_path(tmp_path / "missing.svg", tmp_path / "jobs")


def test_doc_and_envelope(tmp_path):
    doc = {"version": 1, "name": "N", "setups": []}
    p = tmp_path / "a.studio"
    p.write_text(json.dumps({"name": "n", "rev": 3, "doc": doc}))
    o = fileopen.open_path(p, tmp_path)
    assert o.kind == "doc" and json.loads(o.text) == doc


def test_refuses_to_write_into_a_linked_real_jobs_folder(tmp_path):
    real = tmp_path / "real" / "2026-01-01"
    real.mkdir(parents=True)
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    (jobs / "2026-01-01").symlink_to(real, target_is_directory=True)
    import datetime as dt
    src = tmp_path / "a.nc"
    src.write_text("G0 X1\n")
    with pytest.raises(fileopen.OpenRefused, match="links to the real jobs"):
        fileopen.import_gcode(src, jobs, today=dt.date(2026, 1, 1))


# ---------------------------------------------------------------- menus
def _registered_commands() -> set[str]:
    ids = set()
    for p in (REPO / "tools" / "studio" / "js").rglob("*.js"):
        ids |= set(re.findall(r"id: '(studio\.[\w.]+)'", p.read_text()))
        ids |= set(re.findall(r"id: `(studio\.ws)\.\$\{", p.read_text()))
    return ids


def test_every_menu_command_exists_in_the_page():
    ids = _registered_commands()
    for a in menus.all_actions():
        kind, _, name = a.partition(":")
        if kind in ("cmd", "mcmd"):
            assert name in ids, f"menu runs {name}, which Studio does not register"
        elif kind == "ws":
            assert name in dict(menus.WORKSPACES)


def test_file_and_panel_menus_use_the_apps_names():
    """Hunt 2 polish 12: "New Document", "Open from Library…" and "Show/Hide Browser" named things
    the app calls New job, Open job… and Toggle left panel."""
    app_js = (REPO / "tools" / "studio" / "js" / "app.js").read_text()  # where these commands live
    labels = dict(re.findall(r"id: '(studio\.[\w.]+)', label: '([^']+)'", app_js))
    shown = {i.action[4:]: i.title for _t, items in menus.menubar() for i in items
             if i and i.action.startswith("cmd:")}
    for cid in ("studio.file.new", "studio.file.open", "studio.file.save", "studio.view.browser",
                "studio.view.inspector", "studio.view.dock"):
        assert shown[cid].lower() == labels[cid].lower(), (cid, shown[cid], labels[cid])


def test_every_app_action_has_a_handler():
    src = (DESK / "studio_desktop" / "shell_mac.py").read_text()
    for a in menus.all_actions():
        kind, _, name = a.partition(":")
        if kind == "app":
            assert f"def do_{name}(self" in src, name


def test_menu_key_equivalents_are_unique():
    seen = {}
    for _t, items in menus.menubar():
        for it in items:
            if it is menus.SEP or not it.key:
                continue
            k = (it.key, it.mods)
            assert k not in seen, f"{it.title} and {seen.get(k)} share a shortcut"
            seen[k] = it.title
            assert it.mods & menus.CMD, f"{it.title}: a key without Cmd would swallow typing"


def test_standard_menus_present():
    titles = [t for t, _ in menus.menubar()]
    assert titles == ["OtterCNC", "File", "Edit", "View", "Machine", "Window", "Help"]
    app_items = [i.title for i in dict(menus.menubar())["OtterCNC"] if i is not menus.SEP]
    assert "About OtterCNC" in app_items and "Quit OtterCNC" in app_items
    acts = menus.all_actions()
    for a in ("sel:terminate:", "sel:cut:", "sel:copy:", "sel:paste:", "sel:toggleFullScreen:",
              "app:about", "app:open_panel", "app:stop", "app:undo", "app:redo"):
        assert a in acts


# ---------------------------------------------------------------- embedded server
@pytest.fixture(scope="session")
def data_root(tmp_path_factory):
    """One per test session: the server's modules read STUDIO_DATA_ROOT once, at import."""
    root = tmp_path_factory.mktemp("studio-data")
    paths.prepare_data_root(root, REPO)
    return root


@pytest.fixture()
def embedded(data_root):
    from studio_desktop import server
    emb = server.start(data_root, paths.server_argv(paths.Settings(machine="simulator"), ideal=True))
    yield emb
    emb.shutdown("test teardown")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


def _session(emb) -> str:
    """The page's session cookie, as the app's window gets it: from the one-time launch link.
    The server treats a request without it as an agent."""
    try:
        urllib.request.build_opener(_NoRedirect).open(emb.launch_url(), timeout=10)
    except urllib.error.HTTPError as e:
        assert e.code == 303
        return (e.headers.get("Set-Cookie") or "").split(";")[0]
    raise AssertionError("the launch link gave no session")


def _post(emb, path, body):
    r = urllib.request.Request(f"http://127.0.0.1:{emb.port}{path}", json.dumps(body).encode(),
                               {"Content-Type": "application/json", "Cookie": _session(emb)})
    try:
        return json.loads(urllib.request.urlopen(r, timeout=30).read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def _get(emb, path):
    return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{emb.port}{path}", timeout=10).read())


def test_embedded_server_uses_the_data_root_and_serves_studio(embedded, data_root):
    assert embedded.simulated and embedded.port != 8765
    with pytest.raises(urllib.error.HTTPError) as no:  # a plain GET: no page, no session
        urllib.request.urlopen(embedded.url, timeout=10)
    assert no.value.code == 403 and no.value.headers.get("Set-Cookie") is None
    r = urllib.request.Request(embedded.url, headers={"Cookie": _session(embedded)})
    html = urllib.request.urlopen(r, timeout=10).read()
    assert b"<title>OtterCNC</title>" in html
    g = embedded.gserve
    assert g.ROOT == data_root.resolve() and Path(embedded.app.jobs.root).is_relative_to(data_root.resolve())
    from intent import profile
    assert profile.MACHINES == data_root.resolve() / "machines"
    h = _get(embedded, "/api/health")
    assert h == {"ok": True, "app": "studio", "port": embedded.port}


def test_a_second_data_root_in_one_process_is_refused(embedded, tmp_path):
    from studio_desktop import server
    with pytest.raises(RuntimeError, match="another data root"):
        server.import_server(tmp_path)


def test_quit_idle_does_not_stop(embedded):
    _post(embedded, "/api/connect", {})
    time.sleep(0.5)
    assert embedded.busy_reasons() == []
    assert embedded.shutdown() == []


def test_quit_mid_move_stops_the_machine(embedded):
    _post(embedded, "/api/connect", {})
    time.sleep(0.5)
    assert _post(embedded, "/api/home", {}).get("error") is None
    for _ in range(100):
        if _get(embedded, "/api/twin/state").get("homed"):
            break
        time.sleep(0.1)
    plan = _post(embedded, "/api/move/plan", {"target": {"X": -600, "Y": -200, "Z": -10}})
    assert plan.get("ok"), plan
    assert _post(embedded, "/api/move/run", {"plan_id": plan["plan_id"]}).get("started")
    time.sleep(0.5)
    why = embedded.busy_reasons()
    assert why, "a running move must count as in progress"
    seen = []
    orig = embedded.app.stop

    def stop():
        orig()
        wd = embedded.svc.wd
        seen.append(wd.tripped if wd is not None else "no watchdog")
    embedded.app.stop = stop
    assert embedded.shutdown("test quit") == why
    assert seen and seen[0], "quit mid-move must trip the watchdog (feed hold + reset)"


# ---------------------------------------------------------------- a new install starts clean
def test_the_app_has_no_seed_data(monkeypatch):
    monkeypatch.setattr(paths, "frozen", lambda: True)
    assert paths.seed_dir() is None


def test_fresh_data_root_is_empty_of_owner_data(tmp_path):
    root = tmp_path / "OtterCNC"
    assert paths.prepare_data_root(root, None) == []
    for owner in ("positions.json", "calibration", "machines/registry.json", "jobs/2026-12-18"):
        assert not (root / owner).exists(), owner
    assert sorted(p.name for p in (root / "machines").iterdir()) == []


def test_spec_bundles_no_owner_data():
    spec = (DESK / "studio.spec").read_text()
    assert '"seed"' not in spec and "positions.json" not in spec
    assert "stage_tools.stage" in spec  # the public export's files and redactions, no fixtures
    assert 'APP = "OtterCNC"' in spec and 'bundle_identifier="org.ottercnc.OtterCNC"' in spec


def test_staged_tools_carry_no_owner_data(tmp_path):
    import stage_tools
    r = stage_tools.stage(tmp_path / "stage")
    tools = tmp_path / "stage" / "tools"
    assert r["files"] > 100 and (tools / "gserve.py").is_file()
    model = json.loads((tools / "models" / "shapeoko4xl.json").read_text())
    assert "template" in model["sources"] and all(a["lost_motion_um"] == 0.0 for a in model["axes"])
    names = {p.relative_to(tools).as_posix() for p in tools.rglob("*") if p.is_file()}
    assert not any(n.split("/")[-1].startswith("test_") and n.endswith(".py") for n in names)
    assert "twin/js/test_tab.js" in names and "cam/fonts/DejaVuSans-Bold.ttf" in names
    assert not any(n.startswith(("studio/mock/", "release/")) for n in names)
    assert {n for n in names if n.startswith("fixtures/")} == {  # the public source has none of them
        f[len("tools/"):] for f in stage_tools.RUNTIME_FIXTURES if (stage_tools.REPO / f).is_file()}


def test_trust_store_points_https_at_certifi(monkeypatch):
    import certifi
    from studio_desktop import main as M
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    M.trust_store()
    import os
    assert os.environ["SSL_CERT_FILE"] == certifi.where() and os.path.isfile(certifi.where())


def test_menus_match_the_app(monkeypatch):
    """settings.md 12, 14: Help has the AI assistant (refusals point there), Cmd+, is Settings,
    View lists only tabs that exist."""
    from studio_desktop import menus
    bar = dict(menus.menubar())
    assert "cmd:studio.help.assistant" in [i.action for i in bar["Help"] if i]
    comma = [i for i in bar[menus.APP] if i and i.key == ","]
    assert [i.action for i in comma] == ["cmd:studio.view.settings"]
    views = [i.title for i in bar["View"] if i and i.action.startswith("ws:")]
    assert views == ["Control", "Machines"]
    file_ = dict(menus.portable_menubar())["File"]
    assert {"Settings…", "Machine Settings…"} <= {i.title for i in file_ if i}
    assert "cmd:studio.help.assistant" in menus.portable_actions()


def test_about_shows_version_and_build_and_no_draft_text(monkeypatch):
    """settings.md 13."""
    from studio_desktop import about
    monkeypatch.setattr(about, "version_info", lambda: {"version": "0.1.0", "build": "16", "commit": "637431d", "built": "2026-12-21"})
    text = about.about_lines("Simulator")
    assert text.startswith("Version 0.1.0, build 16 (637431d)") and "Machine: Simulator" in text
    for draft in ("plan", "pending", "decides", "SIMULATION"):
        assert draft not in text, draft
    assert about.build_text() == "build 16 (637431d)"
    assert about.about_box_version() == "build 16, 637431d", "macOS adds the parentheses itself"


def test_help_and_unknown_options_never_start_the_app(tmp_path, monkeypatch, capsys):
    """Hunt 2: `OtterCNC --help` started the app on the person's own data folder."""
    import pytest
    from studio_desktop import main as M, paths
    touched = []
    monkeypatch.setattr(paths, "prepare_data_root", lambda *a, **k: touched.append(a))
    monkeypatch.setattr(paths, "default_data_root", lambda: tmp_path / "never")
    with pytest.raises(SystemExit) as e:
        M.main(["OtterCNC", "--help"])
    assert e.value.code in (0, None) and "usage: OtterCNC" in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        M.main(["OtterCNC", "--version-please", "--data-root", str(tmp_path)])
    assert "unknown option: --version-please" in str(e.value.code)
    assert touched == [] and not (tmp_path / "never").exists()
    assert M._unknown_options(["--machine", "simulator", "--data-root", "/x", "--smoke-test", "part.dxf"]) == []


def test_the_app_menu_update_item_follows_the_updater():
    from studio_desktop import menus
    assert menus.update_item_title("none", "") == ("Check for Updates…", True)
    assert menus.update_item_title("offer", "0.1.0 (build 19)") == ("Update to 0.1.0 (build 19)…", True)
    assert menus.update_item_title("error", "0.1.0 (build 19)")[0].startswith("Update to")
    for busy in ("downloading", "verifying", "waiting", "installing"):
        assert menus.update_item_title(busy, "0.1.0 (build 19)") == ("Updating…", False)


def test_about_credits_every_cc_by_sa_model():
    """Each 3D model whose file says it is CC BY-SA must have its maker credited in the About box."""
    from studio_desktop import about
    makers = {"longmill-mk2-30x30": "Sienci Labs", "altmill-4x4": "Sienci Labs", "x-carve-1000mm": "Inventables"}
    models = Path(__file__).resolve().parents[2] / "tools" / "twin" / "js" / "models"
    licensed = {f.stem for f in models.glob("*.js") if "CC BY-SA" in f.read_text()}
    assert licensed == set(makers), "a CC BY-SA model was added or removed: update the About box credit"
    text = about.about_lines("any")
    assert "CC BY-SA 4.0" in text and "with changes" in text
    for maker in makers.values():
        assert maker in text
