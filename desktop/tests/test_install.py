"""Staging and the after-exit helper, per OS. The macOS and Linux helpers are real /bin/sh scripts
and run here for real against fake apps in tmp folders; on macOS the DMG is a real one made with
hdiutil. Windows is faked (the PowerShell command is checked, not run). Every replace test checks
that the user's data folder is byte-for-byte the same afterwards."""
from __future__ import annotations

import hashlib
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

DESK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESK))

from studio_desktop import install, paths  # noqa: E402

MAC = sys.platform == "darwin"


def snapshot(root: Path) -> dict:
    """Every file of the data root and its hash; the updater's own log (an addition) aside."""
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and p.name != "update.log"}


@pytest.fixture()
def data(tmp_path) -> Path:
    """A data root as the app leaves it: settings, machines, jobs, page storage, logs."""
    root = tmp_path / "Application Support" / "OtterCNC"
    paths.prepare_data_root(root, None)
    paths.Settings(machine="usb", first_run_done=True).save(root)
    (root / "machines" / "shapeoko.json").write_text('{"name": "my machine"}')
    (root / "jobs" / "part.nc").write_text("G0 X1\n")
    (root / "ui").mkdir()
    (root / "ui" / "localstorage.json").write_text('{"theme": "dark"}')
    (root / "positions.json").write_text("{}")
    return root


def run_helper(plan: install.Plan, data: Path, relaunch: bool, argv: list[str] | None = None) -> str:
    """Run the real helper against a process that exits, as the app does when it quits."""
    log = data / "logs" / "update.log"
    proc = subprocess.Popen(["sleep", "0.3"])
    cmd = install.helper_command(plan, proc.pid, relaunch, argv or [], log, env={})
    h = subprocess.Popen(cmd, env=install.clean_env(dict(os.environ)))
    proc.wait()  # reap it, as the app's exit would
    h.wait(timeout=30)
    return log.read_text()


# ------------------------------------------------------------------ macOS
def fake_app(where: Path, version: str, bundle_id: str = paths.BUNDLE_ID, sign: bool = True) -> Path:
    app = where / "OtterCNC.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    exe = app / "Contents" / "MacOS" / "OtterCNC"
    exe.write_text("#!/bin/sh\necho \"$@\" > \"$(dirname \"$0\")/../../../launched.txt\"\n")
    exe.chmod(0o755)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier": bundle_id, "CFBundleExecutable": "OtterCNC", "CFBundleName": "OtterCNC",
        "CFBundlePackageType": "APPL", "CFBundleShortVersionString": version}))
    (app / "Contents" / "version.txt").write_text(version)
    if sign and MAC:
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True, capture_output=True)
    return app


def make_dmg(tmp_path: Path, version: str, **kw) -> Path:
    stage = tmp_path / f"dmg-{version}"
    stage.mkdir()
    fake_app(stage, version, **kw)
    os.symlink("/Applications", stage / "Applications")
    dmg = tmp_path / f"OtterCNC-{version}.dmg"
    subprocess.run(["hdiutil", "create", "-quiet", "-volname", "OtterCNC", "-srcfolder", str(stage),
                    "-fs", "HFS+", "-format", "UDZO", "-ov", str(dmg)], check=True)
    return dmg


@pytest.mark.skipif(not MAC, reason="hdiutil, ditto and codesign are macOS tools")
def test_mac_real_dmg_replace_keeps_data(tmp_path, data):
    apps = tmp_path / "Applications"
    apps.mkdir()
    running = fake_app(apps, "1.0")
    dmg = make_dmg(tmp_path, "2.0")
    before = snapshot(data)
    plan = install.prepare(dmg, data, platform="darwin", executable=str(running / "Contents/MacOS/OtterCNC"))
    assert plan.kind == "replace" and plan.target == running and plan.staged == apps / install.MAC_STAGED
    assert (running / "Contents/version.txt").read_text() == "1.0"  # nothing touched while it runs
    log = run_helper(plan, data, relaunch=False)
    assert "replaced" in log, log
    assert (running / "Contents/version.txt").read_text() == "2.0"
    assert not plan.staged.exists() and not (apps / ".OtterCNC.app.old").exists()
    assert snapshot(data) == before


@pytest.mark.skipif(not MAC, reason="hdiutil is macOS only")
def test_mac_refuses_a_dmg_with_another_app(tmp_path, data):
    apps = tmp_path / "Applications"
    apps.mkdir()
    running = fake_app(apps, "1.0")
    dmg = make_dmg(tmp_path, "2.0", bundle_id="com.example.other")
    with pytest.raises(install.InstallError, match="not OtterCNC"):
        install.prepare(dmg, data, platform="darwin", executable=str(running / "Contents/MacOS/OtterCNC"))
    assert not (apps / install.MAC_STAGED).exists()


@pytest.mark.skipif(not MAC, reason="hdiutil is macOS only")
def test_mac_refuses_an_unsigned_app(tmp_path, data):
    apps = tmp_path / "Applications"
    apps.mkdir()
    running = fake_app(apps, "1.0")
    dmg = make_dmg(tmp_path, "2.0", sign=False)
    with pytest.raises(install.InstallError, match="signature"):
        install.prepare(dmg, data, platform="darwin", executable=str(running / "Contents/MacOS/OtterCNC"))


def test_mac_swap_failure_keeps_the_old_app(tmp_path, data):
    apps = tmp_path / "Applications"
    apps.mkdir()
    running = fake_app(apps, "1.0", sign=False)
    plan = install.Plan("replace", "darwin", tmp_path / "x.dmg", running, apps / "missing.app")
    log = run_helper(plan, data, relaunch=False)
    assert "old app kept" in log and (running / "Contents/version.txt").read_text() == "1.0"


def test_mac_relaunch_uses_open_with_the_same_options():
    plan = install.Plan("replace", "darwin", Path("/t/x.dmg"), Path("/Apps/OtterCNC.app"), Path("/Apps/.u.app"))
    cmd = install.helper_command(plan, 42, True, ["--data-root", "/d d", "--machine", "simulator", "/a/part.nc",
                                                   "--smoke-test"], Path("/l.log"),
                                 env={"OTTERCNC_UPDATE_FEED": "http://127.0.0.1:1/latest.json"})
    script = cmd[-1]
    assert "kill -0 42" in script
    assert "open -n --env OTTERCNC_UPDATE_FEED=http://127.0.0.1:1/latest.json /Apps/OtterCNC.app" \
           " --args --data-root '/d d' --machine simulator" in script
    assert "part.nc" not in script and "smoke" not in script


@pytest.mark.parametrize("where,why", [
    ("/private/var/folders/x/AppTranslocation/ABC/d/OtterCNC.app", "disk image"),
    ("/Volumes/OtterCNC/OtterCNC.app", "disk image")])
def test_mac_falls_back_when_run_from_the_dmg(tmp_path, where, why):
    plan = install.prepare(tmp_path / "u.dmg", tmp_path, platform="darwin", executable=where + "/Contents/MacOS/OtterCNC")
    assert plan.kind == "fallback" and why in plan.note and "Applications" in plan.note


def test_mac_falls_back_from_source(tmp_path):
    plan = install.prepare(tmp_path / "u.dmg", tmp_path, platform="darwin", executable="/usr/bin/python3")
    assert plan.kind == "fallback" and "not running as an app" in plan.note


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_mac_falls_back_without_write_access(tmp_path, data):
    apps = tmp_path / "Applications"
    apps.mkdir()
    running = fake_app(apps, "1.0", sign=False)
    apps.chmod(0o555)
    try:
        plan = install.prepare(tmp_path / "u.dmg", data, platform="darwin",
                               executable=str(running / "Contents/MacOS/OtterCNC"))
    finally:
        apps.chmod(0o755)
    assert plan.kind == "fallback" and "can't write" in plan.note


def test_data_inside_the_app_is_refused(tmp_path):
    with pytest.raises(install.InstallError, match="data folder"):
        install.guard_data(tmp_path / "OtterCNC.app", tmp_path / "OtterCNC.app" / "Contents" / "data")
    install.guard_data(tmp_path / "OtterCNC.app", tmp_path / "data")  # beside it is fine


# ------------------------------------------------------------------ Linux (helper runs for real under /bin/sh)
def test_linux_appimage_replace_relaunch_keeps_data(tmp_path, data):
    bin_ = tmp_path / "Apps"
    bin_.mkdir()
    image = bin_ / "OtterCNC.AppImage"
    image.write_text("#!/bin/sh\necho old\n")
    image.chmod(0o755)
    new = tmp_path / "dl" / "OtterCNC-linux-x86_64.AppImage"
    new.parent.mkdir()
    new.write_text(f"#!/bin/sh\necho \"new $*\" > {tmp_path}/launched.txt\n")
    before = snapshot(data)
    plan = install.prepare(new, data, platform="linux", env={"APPIMAGE": str(image)})
    assert plan.kind == "replace" and plan.staged == bin_ / ".OtterCNC.AppImage.update"
    assert os.access(plan.staged, os.X_OK) and image.read_text().endswith("old\n")
    log = run_helper(plan, data, relaunch=True, argv=["--data-root", str(data), "/x/file.svg"])
    assert "replaced" in log, log
    assert "new" in image.read_text() and os.access(image, os.X_OK)
    assert wait_for(lambda: (tmp_path / "launched.txt").exists())
    assert (tmp_path / "launched.txt").read_text().strip() == f"new --data-root {data}"
    assert snapshot(data) == before


def test_linux_without_appimage_falls_back(tmp_path):
    plan = install.prepare(tmp_path / "x.AppImage", tmp_path, platform="linux", env={})
    assert plan.kind == "fallback" and "AppImage" in plan.note


def wait_for(cond, s: float = 5.0) -> bool:
    end = time.time() + s
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


# ------------------------------------------------------------------ Windows (faked: the command is checked)
def test_windows_installer_runs_silently_into_this_install(tmp_path, data):
    inst = tmp_path / "Programs" / "OtterCNC"
    inst.mkdir(parents=True)
    (inst / "OtterCNC.exe").write_text("")
    (inst / "unins000.exe").write_text("")
    setup = tmp_path / "OtterCNC-windows-x64-Setup.exe"
    setup.write_text("")
    plan = install.prepare(setup, data, platform="win32", executable=str(inst / "OtterCNC.exe"))
    assert plan.kind == "replace" and plan.target == inst and plan.staged == setup
    cmd = install.helper_command(plan, 4242, True, ["--data-root", r"C:\D"], Path(r"C:\D\logs\update.log"), env={})
    assert cmd[:2] == ["powershell", "-NoProfile"]
    ps = cmd[-1]
    assert ps.startswith("Wait-Process -Id 4242")
    for a in ("/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/SP-", f'/DIR="{inst}"'):
        assert f"'{a}'" in ps, a
    assert "-Wait -PassThru" in ps and ps.index("Setup.exe") < ps.index("OtterCNC.exe'")
    assert ps.endswith("-ArgumentList '--data-root', 'C:\\D'")
    quiet = install.helper_command(plan, 1, False, [], Path("l.log"), env={})[-1]
    assert "OtterCNC.exe'" not in quiet  # install on quit: no restart


def test_windows_zip_copy_falls_back_to_the_installer(tmp_path):
    folder = tmp_path / "OtterCNC"
    folder.mkdir()
    plan = install.prepare(tmp_path / "Setup.exe", tmp_path / "data", platform="win32",
                           executable=str(folder / "OtterCNC.exe"))
    assert plan.kind == "fallback" and "installer" in plan.note


def test_windows_installer_script_supports_the_silent_update():
    iss = (DESK / "windows" / "ottercnc.iss").read_text()
    assert "PrivilegesRequired=lowest" in iss and "[InstallDelete]" in iss and "skipifsilent" in iss
    assert "{localappdata}\\Programs\\OtterCNC" in iss and "APPDATA" in iss


def test_powershell_quoting():
    assert install._ps("it's") == "'it''s'"


# ------------------------------------------------------------------ shared
def test_keep_args_and_clean_env():
    assert install.keep_args(["--debug", "f.svg", "--data-root", "/d", "--smoke-test", "--machine", "usb"]) == \
        ["--debug", "--data-root", "/d", "--machine", "usb"]
    env = install.clean_env({"PATH": "/bin", "APPIMAGE": "/a", "APPDIR": "/m", "_PYI_X": "1", "_MEIPASS2": "x",
                             "LD_LIBRARY_PATH": "/tmp/_MEI", "LD_LIBRARY_PATH_ORIG": "/usr/lib"})
    assert env == {"PATH": "/bin", "LD_LIBRARY_PATH": "/usr/lib"}


def test_fallback_opens_the_download(tmp_path):
    seen = []
    install.open_fallback(install.fallback("darwin", tmp_path / "u.dmg", "x"), seen.append)
    install.open_fallback(install.fallback("linux", tmp_path / "u.AppImage", "x"), seen.append)
    assert seen == [tmp_path / "u.dmg", tmp_path]


def test_launch_helper_is_detached_and_logged(tmp_path):
    got = {}
    plan = install.Plan("replace", "linux", tmp_path / "a", tmp_path / "b", tmp_path / "c")
    install.launch_helper(plan, True, tmp_path, ["--debug"], popen=lambda cmd, **kw: got.update(cmd=cmd, **kw))
    assert got["start_new_session"] is True and got["cmd"][0] == "/bin/sh"
    assert "relaunch True" in (tmp_path / "logs" / "update.log").read_text()
    shutil.rmtree(tmp_path / "logs")
