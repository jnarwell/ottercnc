"""The update chip's flow in the controller, with the page and the OS steps faked: offer ->
click -> download -> verify -> stage -> install only when the server says idle (else "Update
after this job") -> quit -> the helper. Also Restart and the quit guard."""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

DESK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESK))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_release import FakeRelease  # noqa: E402
from studio_desktop import core, install, paths, server, update, updater  # noqa: E402

CURRENT = {"version": "0.1.0", "build": "40", "commit": "abc", "built": "2026-12-21"}
ASSET = "OtterCNC-mac-apple-silicon.dmg"


class FakePage:
    """The page side: records chip states, answers takeUpdateAction from a queue."""

    def __init__(self) -> None:
        self.chips: list[dict] = []
        self.actions: list[str] = []
        self.quits = 0
        self.alerts: list[tuple] = []

    def on_ui(self, fn, *args):
        fn(*args)

    def run_js(self, call, done=None):
        res = True
        if "updateChip" in call.body:
            self.chips.append(dict(call.args["s"]))
        elif "takeUpdateAction" in call.body:
            res = self.actions.pop(0) if self.actions else None
        if done is not None:
            done(res, None)

    def request_quit(self):
        self.quits += 1

    def alert(self, title, text):
        self.alerts.append((title, text))

    def kinds(self) -> list[str]:
        out = []
        for c in self.chips:
            if not out or out[-1] != c["kind"]:
                out.append(c["kind"])
        return out


class Emb:
    """Just what the controller asks of the embedded server."""

    def __init__(self) -> None:
        self.why: list[str] = []
        self.shut = 0

    def update_blockers(self):
        return list(self.why)

    def busy_reasons(self):
        return list(self.why)

    def shutdown(self, reason):
        self.shut += 1
        return []


def wait_for(cond, s: float = 10.0) -> bool:
    end = time.time() + s
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture()
def rel():
    r = FakeRelease()
    r.add(ASSET, b"dmg bytes " * 20_000)
    yield r
    r.close()


@pytest.fixture()
def ctl(tmp_path, monkeypatch):
    monkeypatch.setattr(core.about, "version_info", lambda: CURRENT)
    monkeypatch.setattr(updater.about, "version_info", lambda: CURRENT)
    monkeypatch.setattr(update, "asset_name", lambda *a, **k: ASSET)
    monkeypatch.setattr(updater, "ACTION_POLL_S", 0.01)
    monkeypatch.setattr(updater, "WAIT_POLL_S", 0.02)
    page = FakePage()
    c = core.Controller(tmp_path, paths.Settings(), {}, shell=page)
    c.embedded = Emb()
    c.page = page
    yield c
    c.quitting = True


@pytest.fixture()
def staged(monkeypatch, tmp_path):
    """install.prepare and launch_helper faked: records what would run."""
    calls = SimpleNamespace(prepare=[], helper=[], opened=[])

    def prepare(path, root, **kw):
        calls.prepare.append(path)
        return install.Plan("replace", "darwin", path, tmp_path / "OtterCNC.app", tmp_path / ".OtterCNC-update.app")
    monkeypatch.setattr(install, "prepare", prepare)
    monkeypatch.setattr(install, "launch_helper", lambda plan, relaunch, root, argv=None: calls.helper.append(relaunch))
    monkeypatch.setattr(install, "open_fallback", lambda plan: calls.opened.append(plan))
    return calls


def test_offer_click_download_install_restart(ctl, rel, staged):
    assert ctl.check_for_update(rel.feed_url).version == "9.9.9"
    assert ctl.page.chips[0]["kind"] == "offer" and ctl.page.chips[0]["direct"] is True
    assert ctl.page.chips[0]["version"] == "9.9.9"
    ctl.page.actions.append("install")  # the person clicks "Update to 9.9.9"
    assert wait_for(lambda: ctl.page.quits == 1)
    assert ctl.page.kinds() == ["offer", "downloading", "verifying", "installing"]
    assert staged.prepare[0].read_bytes() == rel.files[ASSET] and ctl.update_quit
    ctl.shutdown()  # the shell's quit path
    assert staged.helper == [True]  # install and start the new build
    ctl.shutdown()
    assert staged.helper == [True]  # once


def test_busy_waits_then_installs_at_the_first_idle_moment(ctl, rel, staged):
    ctl.embedded.why = ["job running"]
    ctl.check_for_update(rel.feed_url)
    ctl.page.actions.append("install")
    assert wait_for(lambda: "waiting" in ctl.page.kinds())
    time.sleep(0.2)
    assert ctl.page.quits == 0 and not ctl.update_quit  # never while busy
    assert [c for c in ctl.page.chips if c["kind"] == "waiting"][0]["text"] == "job running"
    ctl.embedded.why = []  # the job ends
    assert wait_for(lambda: ctl.page.quits == 1)
    assert ctl.page.kinds()[-1] == "installing"


@pytest.mark.parametrize("why", [["job paused"], ["machine Hold"], ["machine Jog"], ["busy: probe"]])
def test_every_busy_reason_blocks_the_install(ctl, rel, staged, why):
    ctl.embedded.why = why
    ctl.check_for_update(rel.feed_url)
    ctl.page.actions.append("install")
    assert wait_for(lambda: "waiting" in ctl.page.kinds())
    time.sleep(0.15)
    assert ctl.page.quits == 0
    ctl.shutdown()  # quitting while it waits installs on the way out, without a restart
    assert staged.helper == [False]


def test_busy_again_at_quit_cancels_the_quit_and_waits(ctl, rel, staged):
    ctl.check_for_update(rel.feed_url)
    ctl.page.actions.append("install")
    assert wait_for(lambda: ctl.page.quits == 1)
    ctl.embedded.why = ["machine Run"]  # someone started a jog in between
    assert ctl.refuse_update_quit() is True and not ctl.update_quit
    assert ctl.page.kinds()[-1] == "waiting"
    ctl.embedded.why = []
    assert wait_for(lambda: ctl.page.quits == 2)
    assert ctl.refuse_update_quit() is False  # idle now: the quit goes ahead


def test_checksum_mismatch_shows_an_error_and_installs_nothing(ctl, rel, staged):
    rel.sums_override = f"{'f' * 64}  {ASSET}\n"
    ctl.check_for_update(rel.feed_url)
    ctl.page.actions.append("install")
    assert wait_for(lambda: "error" in ctl.page.kinds())
    err = [c for c in ctl.page.chips if c["kind"] == "error"][-1]
    assert "checksum mismatch" in err["text"]
    assert staged.prepare == [] and ctl.page.quits == 0 and not ctl.updater.ready()
    ctl.shutdown()
    assert staged.helper == []
    rel.sums_override = None  # Retry works once the release is right
    ctl.page.actions.append("install")
    assert wait_for(lambda: ctl.page.quits == 1)


def test_cant_replace_opens_the_installer_with_a_note(ctl, rel, staged, monkeypatch):
    monkeypatch.setattr(install, "prepare", lambda path, root, **kw: install.fallback("darwin", path, "no write access"))
    ctl.check_for_update(rel.feed_url)
    ctl.page.actions.append("install")
    assert wait_for(lambda: "manual" in ctl.page.kinds())
    assert len(staged.opened) == 1 and ctl.page.quits == 0
    assert "no write access" in ctl.page.chips[-1]["text"]


def test_dismiss_stops_polling(ctl, rel, staged):
    ctl.check_for_update(rel.feed_url)
    ctl.page.actions.append("dismiss")
    assert wait_for(lambda: ctl.updater.dismissed)
    assert wait_for(lambda: not ctl.updater._polling)


def test_manual_check_says_up_to_date_or_offline(ctl, rel):
    rel.version, rel.build = "0.1.0", 40
    assert ctl.check_for_update(rel.feed_url, manual=True) is None
    assert ctl.page.alerts[-1][0] == "OtterCNC is up to date"
    assert ctl.check_for_update("http://127.0.0.1:9/latest.json", manual=True) is None
    assert ctl.page.alerts[-1][0] == "Couldn't check for updates"


def test_manual_offer_reshows_a_dismissed_chip(ctl, rel):
    ctl.check_for_update(rel.feed_url, manual=True)
    assert ctl.page.chips[-1]["force"] is True


def test_restart_refused_while_busy(ctl, monkeypatch):
    relaunched = []
    monkeypatch.setattr(core, "relaunch", lambda: relaunched.append(1))
    ctl.embedded.why = ["job paused"]
    assert ctl.restart() == ["job paused"] and ctl.page.quits == 0
    ctl.embedded.why = []
    assert ctl.restart() == [] and ctl.page.quits == 1
    ctl.shutdown()
    assert relaunched == [1]


def test_menus_have_restart_and_check_for_updates():
    from studio_desktop import menus
    for acts in (menus.all_actions(), menus.portable_actions()):
        assert "app:restart" in acts and "app:check_updates" in acts
    app_menu = [i.title for i in menus.menubar()[0][1] if i is not menus.SEP]
    i = app_menu.index("Check for Updates…")
    assert app_menu[i + 1:i + 3] == ["Check for Updates at Launch", "Restart OtterCNC"]


# ------------------------------------------------------------------ what "busy" means, asked of the server
def fake_server(job_running=False, prog_state=None, grbl="Idle", busy=None):
    jobs = SimpleNamespace(running=lambda: job_running, prog={"state": prog_state} if prog_state else {})
    app = SimpleNamespace(jobs=jobs, ex=SimpleNamespace(state={}), gauge_test=None)
    svc = SimpleNamespace(st=SimpleNamespace(busy=busy), link=SimpleNamespace(status=SimpleNamespace(state=grbl)))
    return app, svc


@pytest.mark.parametrize("kw,expect", [
    ({}, []),
    ({"grbl": "Alarm"}, []),
    ({"prog_state": "done"}, []),
    ({"prog_state": "stopped"}, []),
    ({"job_running": True, "prog_state": "running"}, ["job running"]),
    ({"prog_state": "paused"}, ["job paused"]),
    ({"grbl": "Hold:0"}, ["machine Hold:0"]),
    ({"grbl": "Jog"}, ["machine Jog"]),
    ({"busy": "probe"}, ["busy: probe"]),
])
def test_update_blockers(kw, expect):
    assert server.update_blockers(*fake_server(**kw)) == expect


def test_same_version_newer_build_names_the_build(ctl, rel):
    rel.version, rel.build = "0.1.0", 77
    ctl.check_for_update(rel.feed_url)
    assert ctl.page.chips[0]["version"] == "0.1.0 (build 77)"


def test_update_loop_rechecks_while_open_and_offers_each_build_once(monkeypatch):
    """The app asks the feed again while it stays open; a build already offered (and maybe
    dismissed) is not offered again, a newer one is."""
    import types
    from studio_desktop import core, update
    builds = iter([24, 24, 25, 25])
    fake = types.SimpleNamespace(quitting=False, offers=[],
                                 settings=types.SimpleNamespace(update_check=True))
    fake.updater = types.SimpleNamespace(state="none", offer=lambda u: fake.offers.append(u.build))

    def fetch(cur, url):
        try:
            b = next(builds)
        except StopIteration:
            fake.quitting = True
            return None, None
        return update.Update(version="0.1.0", page="", notes="", build=b), None
    monkeypatch.setattr(update, "fetch", fetch)
    core.Controller.update_loop(fake, every_s=0.001)
    assert fake.offers == [24, 25]


# ------------------------------------------------------------------ Settings > Updates (the page's own copy of the menu items)
def test_settings_check_now_answers_inline_and_offers_like_the_menu(ctl, rel):
    rel.version, rel.build = "0.1.0", 40
    assert ctl.check_now(rel.feed_url) == {"result": "current", "text": "Version 0.1.0 (build 40) is the newest."}
    assert ctl.check_now("http://127.0.0.1:9/latest.json")["result"] == "error"
    assert ctl.page.alerts == []  # said in the page, never a dialog
    rel.version, rel.build = "9.9.9", 999
    assert ctl.check_now(rel.feed_url) == {"result": "offer", "version": "9.9.9"}
    assert ctl.page.chips[-1]["kind"] == "offer" and ctl.page.chips[-1]["force"] is True  # shown again after ×
    info = ctl.update_info()
    assert info["state"] == "offer" and info["offered"] == "9.9.9" and info["version"] == "0.1.0"
    assert info["text"] == "Version 0.1.0, build 40 (abc)" and info["check"] is True


def test_settings_check_now_asks_nothing_while_an_update_is_under_way(ctl, rel):
    ctl.updater.found = update.Update(version="9.9.9", page="", notes="", build=999)
    ctl.updater.state = "waiting"
    hits = len(rel.hits)
    said = ctl.check_now(rel.feed_url)
    assert said["result"] == "updating" and said["version"] == "9.9.9" and len(rel.hits) == hits


def test_the_settings_switch_is_the_menus_switch_and_starts_the_checks(ctl, monkeypatch):
    started = []
    monkeypatch.setattr(core.Controller, "update_loop", lambda self, every_s=0: started.append(1))
    ctl.set_update_check(False)
    assert paths.Settings.load(ctl.root).update_check is False and ctl.update_info()["check"] is False
    ctl.set_update_check(True)  # turned on while open: the checks begin now, once
    ctl.set_update_check(True)
    assert paths.Settings.load(ctl.root).update_check is True
    assert wait_for(lambda: started == [1]) and ctl._update_loop_started


def test_the_desktop_hands_the_server_its_update_controls(tmp_path, monkeypatch):
    seen = SimpleNamespace(page=None)

    class Shell:
        def on_ui(self, fn, *a):
            fn(*a)

        def show_page(self, url):
            seen.page = url

    emb = SimpleNamespace(app=SimpleNamespace(), launch_url=lambda: "http://x/studio/?launch=t")
    monkeypatch.setattr(core.server, "start", lambda root, argv: emb)
    monkeypatch.setattr(core.update, "clear_downloads", lambda root: None)
    c = core.Controller(tmp_path, paths.Settings(update_check=False), {}, shell=Shell())
    c.start_server()
    d = emb.app.desktop
    assert d["updates"] == c.update_info and d["check_updates"] == c.check_now
    assert d["set_update_check"] == c.set_update_check and seen.page


def test_mac_menu_checkmark_follows_the_page_switch():
    src = (DESK / "studio_desktop" / "shell_mac.py").read_text()
    i = src.index("def validateMenuItem_")
    assert 'getattr(self, "update_item", None)' in src[i:i + 900] and "update_check else 0" in src[i:i + 900]
