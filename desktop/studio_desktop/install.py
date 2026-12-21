"""Updates, part 2: put a verified download in place of the running app, then start it.

prepare() stages the new build while the app still runs (nothing the running app uses is
touched); helper_command() is a small detached script that waits for this process to exit,
swaps the new build in and, for "Update now", starts it. The user's data (the data root:
~/Library/Application Support/OtterCNC, %APPDATA%\\OtterCNC, ~/.local/share/OtterCNC) is never
inside what is replaced, and prepare() refuses if it were.

  macOS    mount the DMG (hdiutil, read-only, hidden), copy OtterCNC.app beside the running
           bundle as .OtterCNC-update.app, check its signature and bundle id, unmount. After
           exit: running bundle -> .old, staged -> bundle (undone if the second move fails),
           then `open -n` it.
  Windows  after exit: the Inno Setup installer with /SILENT /SUPPRESSMSGBOXES /NORESTART
           /CLOSEAPPLICATIONS /SP- /DIR=<this install>, then OtterCNC.exe.
  Linux    copy the AppImage beside the running one (chmod 755); after exit, rename it over
           $APPIMAGE and start it.

Anything that can't be replaced (no write access, an app run from the DMG or translocated by
Gatekeeper, the Windows zip, Linux not run as an AppImage) falls back: the download is opened
with the system (the DMG or installer) and the chip says one line about it.
"""
from __future__ import annotations

import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, NamedTuple

from . import paths

MAC_STAGED = ".OtterCNC-update.app"
WIN_SETUP_ARGS = ("/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/SP-")
KEEP_VALUE = ("--data-root", "--machine")
KEEP_FLAG = ("--portd", "--ideal", "--debug", "--log-file")
PASS_ENV = ("OTTERCNC_UPDATE_FEED",)
Runner = Callable[..., subprocess.CompletedProcess]


class Plan(NamedTuple):
    kind: str            # "replace": swapped after exit; "fallback": open the download, say why
    platform: str
    download: Path
    target: Path | None = None  # the bundle, the install folder, or the AppImage file
    staged: Path | None = None  # what goes in its place (macOS, Linux) or the installer (Windows)
    note: str = ""


class InstallError(Exception):
    """Staging failed; str() is the one line the chip shows."""


def writable(p: Path) -> bool:
    return p.exists() and os.access(p, os.W_OK)


def mac_bundle(executable: str) -> Path | None:
    """…/OtterCNC.app for …/OtterCNC.app/Contents/MacOS/OtterCNC; None from source."""
    p = Path(executable).resolve()
    b = p.parents[2] if len(p.parents) > 2 else None
    return b if b is not None and b.suffix == ".app" and p.parent.name == "MacOS" else None


def guard_data(target: Path, data_root: Path) -> None:
    """The user's data must not be inside what is replaced."""
    t, d = Path(target).resolve(), Path(data_root).resolve()
    if d == t or t in d.parents:
        raise InstallError(f"the data folder {d} is inside {t}; not replacing it")


def fallback(platform: str, download: Path, why: str) -> Plan:
    what = {"darwin": "Drag OtterCNC from the window that opened into Applications",
            "win32": "Run the installer that opened"}.get(platform, "Replace your OtterCNC AppImage with the downloaded one")
    return Plan("fallback", platform, download, note=f"{why}. {what}.")


def _run(runner: Runner, cmd: list[str], what: str, timeout: float = 300) -> subprocess.CompletedProcess:
    r = runner(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise InstallError(f"{what} failed: {(r.stderr or r.stdout or '').strip()[:160]}")
    return r


# ------------------------------------------------------------------ macOS
def stage_mac(download: Path, bundle: Path, runner: Runner = subprocess.run) -> Path:
    """Copy OtterCNC.app out of the DMG to .OtterCNC-update.app beside bundle; return it."""
    staged = bundle.parent / MAC_STAGED
    shutil.rmtree(staged, ignore_errors=True)
    mnt = Path(tempfile.mkdtemp(prefix="ottercnc-dmg-"))
    _run(runner, ["hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", str(mnt),
                  str(download)], "mounting the update")
    try:
        apps = sorted(p for p in mnt.glob("*.app") if p.is_dir())
        if not apps:
            raise InstallError("the update has no OtterCNC.app inside")
        _run(runner, ["ditto", str(apps[0]), str(staged)], "copying the update")
    finally:
        runner(["hdiutil", "detach", "-quiet", "-force", str(mnt)], capture_output=True, text=True, timeout=120)
        shutil.rmtree(mnt, ignore_errors=True)
    try:
        info = plistlib.loads((staged / "Contents" / "Info.plist").read_bytes())
        if info.get("CFBundleIdentifier") != paths.BUNDLE_ID:
            raise InstallError(f"the update is {info.get('CFBundleIdentifier')!r}, not OtterCNC")
        _run(runner, ["codesign", "--verify", "--deep", "--strict", str(staged)], "checking the update's signature")
    except (OSError, ValueError, InstallError):
        shutil.rmtree(staged, ignore_errors=True)
        raise
    return staged


def prepare_mac(download: Path, executable: str, data_root: Path, runner: Runner) -> Plan:
    bundle = mac_bundle(executable)
    if bundle is None:
        return fallback("darwin", download, "OtterCNC is not running as an app")
    s = str(bundle)
    if "/AppTranslocation/" in s or s.startswith("/Volumes/"):
        return fallback("darwin", download, "OtterCNC is running from the disk image, not Applications")
    if not (writable(bundle.parent) and writable(bundle)):
        return fallback("darwin", download, f"OtterCNC can't write to {bundle.parent}")
    guard_data(bundle, data_root)
    return Plan("replace", "darwin", download, bundle, stage_mac(download, bundle, runner))


# ------------------------------------------------------------------ Windows
def prepare_windows(download: Path, executable: str, data_root: Path) -> Plan:
    folder = Path(executable).resolve().parent
    if not (folder / "unins000.exe").exists():
        return fallback("win32", download, "OtterCNC was not installed with the installer (zip copy)")
    if not writable(folder):
        return fallback("win32", download, f"OtterCNC can't write to {folder}")
    guard_data(folder, data_root)
    return Plan("replace", "win32", download, folder, download)


# ------------------------------------------------------------------ Linux
def prepare_linux(download: Path, env: dict, data_root: Path) -> Plan:
    image = env.get("APPIMAGE")
    if not image:
        return fallback("linux", download, "OtterCNC is not running as an AppImage")
    target = Path(image)
    if not (writable(target.parent) and writable(target)):
        return fallback("linux", download, f"OtterCNC can't write to {target.parent}")
    guard_data(target, data_root)
    staged = target.with_name(f".{target.name}.update")
    shutil.copyfile(download, staged)
    os.chmod(staged, 0o755)
    return Plan("replace", "linux", download, target, staged)


def prepare(download: Path, data_root: Path, platform: str = sys.platform, executable: str | None = None,
            env: dict | None = None, runner: Runner = subprocess.run) -> Plan:
    """Stage the verified download for this OS; a fallback Plan when it can't replace the app."""
    executable = executable or sys.executable
    env = dict(os.environ if env is None else env)
    if platform == "darwin":
        return prepare_mac(download, executable, data_root, runner)
    if platform == "win32":
        return prepare_windows(download, executable, data_root)
    return prepare_linux(download, env, data_root)


# ------------------------------------------------------------------ after exit
def keep_args(argv: list[str]) -> list[str]:
    """The options the new build should start with (data root, machine, debug…); not files."""
    out, i = [], 0
    while i < len(argv):
        a = argv[i]
        if a in KEEP_VALUE and i + 1 < len(argv):
            out += [a, argv[i + 1]]
            i += 2
            continue
        if a in KEEP_FLAG:
            out.append(a)
        i += 1
    return out


def clean_env(env: dict) -> dict:
    """The helper's environment without the frozen app's and the AppImage's own settings."""
    out = {k: v for k, v in env.items() if not k.startswith(("_PYI", "_MEI", "APPDIR", "APPIMAGE", "ARGV0", "OWD"))}
    for var in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        orig = env.get(f"{var}_ORIG")
        out.pop(f"{var}_ORIG", None)
        if orig:
            out[var] = orig
        else:
            out.pop(var, None)
    return out


def _ps(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def helper_command(plan: Plan, pid: int, relaunch: bool, argv: list[str], log: Path,
                   env: dict | None = None) -> list[str]:
    """The detached command that finishes the update once `pid` has exited."""
    env = os.environ if env is None else env
    args = keep_args(argv)
    if plan.platform == "win32":
        exe = plan.target / f"{paths.APP_NAME}.exe"
        setup = ", ".join(_ps(a) for a in (*WIN_SETUP_ARGS, f'/DIR="{plan.target}"', f'/LOG="{log}.setup.txt"'))
        start = (f"; Start-Process -FilePath {_ps(exe)}"
                 + (f" -ArgumentList {', '.join(_ps(a) for a in args)}" if args else "")) if relaunch else ""
        return ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
                f"Wait-Process -Id {pid} -ErrorAction SilentlyContinue; "
                f"$p = Start-Process -FilePath {_ps(plan.staged)} -ArgumentList {setup} -Wait -PassThru; "
                f"Add-Content -Path {_ps(log)} -Value ('installer exit ' + $p.ExitCode){start}"]
    q = shlex.quote
    t, s = q(str(plan.target)), q(str(plan.staged))
    wait = f"while kill -0 {pid} 2>/dev/null; do sleep 0.2; done; echo \"$(date) installing\"; "
    if plan.platform == "darwin":
        old = q(str(plan.target.with_name(f".{plan.target.name}.old")))
        swap = (f"rm -rf {old}; if mv {t} {old}; then if mv {s} {t}; then rm -rf {old}; echo replaced; "
                f"else mv {old} {t}; echo 'swap failed, old app kept'; fi; else echo 'could not move the app'; fi; ")
        envs = "".join(f" --env {q(k + '=' + env[k])}" for k in PASS_ENV if env.get(k))
        start = f"open -n{envs} {t}" + (" --args " + " ".join(q(a) for a in args) if args else "")
    else:
        swap = f"if mv -f {s} {t}; then echo replaced; else echo 'swap failed, old AppImage kept'; fi; "
        start = " ".join(q(a) for a in [str(plan.target), *args]) + " >/dev/null 2>&1 &"
    tail = f"echo \"$(date) starting\"; {start}" if relaunch else "echo done"
    return ["/bin/sh", "-c", f"exec >>{q(str(log))} 2>&1; {wait}{swap}{tail}"]


def launch_helper(plan: Plan, relaunch: bool, data_root: Path, argv: list[str] | None = None,
                  popen=subprocess.Popen) -> list[str]:
    """Start the helper detached; it outlives this process. Returns the command (for the log)."""
    log = Path(data_root) / "logs" / "update.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a") as f:
        f.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} update {plan.download.name} "
                f"-> {plan.target} (relaunch {relaunch})\n")
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = helper_command(plan, os.getpid(), relaunch, argv, log)
    flags = {"creationflags": 0x00000008 | 0x00000200} if plan.platform == "win32" else {"start_new_session": True}
    popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
          close_fds=True, env=clean_env(dict(os.environ)), **flags)
    print(f"desktop: update helper started ({'install and restart' if relaunch else 'install on quit'})", flush=True)
    return cmd


def open_fallback(plan: Plan, opener: Callable[[Path], None] | None = None) -> None:
    """Show the download the person finishes by hand: the DMG or installer opens; on Linux the folder."""
    from .core import open_with_system
    opener = opener or open_with_system
    opener(plan.download.parent if plan.platform not in ("darwin", "win32") else plan.download)
