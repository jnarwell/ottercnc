"""The parts every shell shares and the Windows/Linux specifics that run anywhere: data folders,
portd availability, the portable menus, command-line files, the one-instance hand-over, the
page-call wrapper, relaunch commands."""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

DESK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESK))

from studio_desktop import core, main, menus, paths  # noqa: E402

HOME = Path("/home/op")


@pytest.mark.parametrize("platform,env,want", [
    ("darwin", {}, HOME / "Library" / "Application Support" / "OtterCNC"),
    ("win32", {"APPDATA": r"C:\Users\op\AppData\Roaming"}, Path(r"C:\Users\op\AppData\Roaming") / "OtterCNC"),
    ("win32", {}, HOME / "AppData" / "Roaming" / "OtterCNC"),
    ("linux", {}, HOME / ".local" / "share" / "OtterCNC"),
    ("linux", {"XDG_DATA_HOME": "/data/xdg"}, Path("/data/xdg/OtterCNC")),
    ("linux", {"XDG_DATA_HOME": "relative/ignored"}, HOME / ".local" / "share" / "OtterCNC"),
])
def test_platform_data_root(platform, env, want):
    assert paths.platform_data_root(platform, env, HOME) == want


def test_portd_only_where_unix_sockets_and_fork_exist(monkeypatch):
    assert paths.portd_available("darwin") and paths.portd_available("linux")
    assert not paths.portd_available("win32")
    monkeypatch.setattr(paths, "portd_available", lambda platform=sys.platform: False)
    usb = paths.server_argv(paths.Settings(machine="usb", portd=True))
    assert "--portd" not in usb and "--real-port-ok" in usb  # Windows: the port stays in the app process
    assert "--portd" not in paths.server_argv(paths.Settings(machine="simulator"), portd=True)


def test_portable_menus_have_handlers_and_no_cocoa_selectors():
    src = (DESK / "studio_desktop" / "shell_web.py").read_text()
    titles = [t for t, _ in menus.portable_menubar()]
    assert titles == ["File", "Edit", "View", "Machine", "Window", "Help"]
    for a in menus.portable_actions():
        kind, _, name = a.partition(":")
        assert kind != "sel", a
        if kind == "app":
            assert f"def do_{name}(self" in src, name
    file_items = [i.title for i in dict(menus.portable_menubar())["File"] if i is not menus.SEP]
    assert file_items[-1] == "Exit" and "Settings…" in file_items
    assert "Check for Updates at Launch" in file_items
    help_items = [i.title for i in dict(menus.portable_menubar())["Help"] if i is not menus.SEP]
    assert "About OtterCNC" in help_items and not any("Finder" in t for t in help_items)
    for _t, items in menus.portable_menubar():  # no doubled or trailing separators
        for a, b in zip(items, items[1:]):
            assert not (a is menus.SEP and b is menus.SEP)
        assert items[0] is not menus.SEP and items[-1] is not menus.SEP


def test_files_on_the_command_line(tmp_path):
    f = tmp_path / "part.svg"
    f.write_text("<svg/>")
    root = tmp_path / "root"
    args = ["--data-root", str(root), "--smoke-test", str(f), str(tmp_path / "missing.nc"), "-psn_0_1"]
    assert main._files(args) == [f.resolve()]
    assert main._files(["--machine", "usb"]) == []


def test_shell_choice():
    assert main.shell_module("darwin", {}) == "shell_mac"
    assert main.shell_module("darwin", {"STUDIO_SHELL": "web"}) == "shell_web"
    assert main.shell_module("win32", {}) == "shell_web"
    assert main.shell_module("linux", {}) == "shell_web"


def test_one_instance_hands_files_over(tmp_path):
    (tmp_path / "run").mkdir()
    got, ev = [], threading.Event()
    first = core.InstanceGate(tmp_path)
    first.listen(lambda files: (got.extend(files), ev.set()))
    try:
        assert core.InstanceGate(tmp_path).forward([tmp_path / "a.svg"])
        assert ev.wait(5) and got == [tmp_path / "a.svg"]
        d = json.loads((tmp_path / "run" / "instance.json").read_text())
        d["token"] = "wrong"
        (tmp_path / "run" / "instance.json").write_text(json.dumps(d))
        assert not core.InstanceGate(tmp_path).forward([tmp_path / "b.svg"])  # a stranger is refused
    finally:
        first.close()
    assert not core.InstanceGate(tmp_path).forward([])  # nobody listening: start normally


def test_storage_save_drops_the_seed_flag_and_rejects_junk(tmp_path):
    assert core.save_storage(tmp_path, json.dumps({"a": "1", core.SEEDED_FLAG: "1"}))
    assert core.load_storage(tmp_path) == {"a": "1"}
    assert not core.save_storage(tmp_path, "[1, 2]") and not core.save_storage(tmp_path, "nope")
    assert core.SEEDED_FLAG in core.storage_seed_js(tmp_path)


def test_js_expr_passes_arguments_as_json():
    e = core.js_expr(core.JsCall("return n + t;", {"n": "a\"b", "t": "</script>"}))
    assert e.startswith("(async ({n, t}) =>") and json.dumps({"n": "a\"b", "t": "</script>"}) in e


def test_relaunch_commands():
    mac = core.relaunch_command(42, True, "/Applications/Studio.app/Contents/MacOS/Studio", [], "darwin")
    assert mac[0] == "/bin/sh" and 'open -n "/Applications/Studio.app"' in mac[-1] and "kill -0 42" in mac[-1]
    lin = core.relaunch_command(42, False, "/usr/bin/python3", ["studio_main.py", "--machine", "usb", "--debug"],
                                "linux")
    assert "--machine" not in lin[-1] and '"--debug"' in lin[-1]
    win = core.relaunch_command(42, True, r"C:\Program Files\Studio\Studio.exe", ["--machine", "usb"], "win32")
    assert win[0] == "powershell" and "Wait-Process -Id 42" in win[-1] and "usb" not in win[-1]


# ---------------------------------------------------------------- the folder chooser (Haas programs)
class _FolderShell:
    """A shell whose chooser answers on its own UI thread, as the real ones do."""

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def on_ui(self, fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    def pick_folder(self, start, done):
        self.asked.append(start)
        done(self.answer)


def test_pick_folder_waits_for_the_shells_chooser(tmp_path):
    sh = _FolderShell(str(tmp_path / "USB"))
    c = core.Controller(tmp_path, paths.Settings(), {}, shell=sh)
    assert c.pick_folder("/Volumes") == str(tmp_path / "USB")
    assert sh.asked == ["/Volumes"]


def test_pick_folder_cancelled_or_unanswered_is_none(tmp_path):
    assert core.Controller(tmp_path, paths.Settings(), {}, shell=_FolderShell(None)).pick_folder("") is None

    class Silent(_FolderShell):
        def pick_folder(self, start, done):
            pass
    assert core.Controller(tmp_path, paths.Settings(), {}, shell=Silent(None)).pick_folder("", timeout_s=0.05) is None


def test_every_shell_has_a_folder_chooser():
    src = {n: (DESK / "studio_desktop" / f"{n}.py").read_text() for n in ("shell_mac", "shell_web")}
    assert "def pick_folder(self, start: str, done)" in src["shell_mac"] and "setCanChooseDirectories_(True)" in src["shell_mac"]
    assert "def pick_folder(self, start: str, done)" in src["shell_web"] and "FileDialog.FOLDER" in src["shell_web"]


def test_the_packaged_python_reads_utf8_everywhere():
    """Build 40's first Windows build died at the start on a curly quote in a machine file (cp1252).
    The name is PyInstaller's own: "X utf8_mode=1" is ignored in silence. The smoke test checks the built app."""
    from pathlib import Path
    spec = (Path(__file__).resolve().parents[1] / "studio.spec").read_text(encoding="utf-8")
    assert '("X utf8", None, "OPTION")' in spec
