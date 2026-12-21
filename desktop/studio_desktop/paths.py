"""Where the desktop app finds its code, its seed data, and the user's data.

Frozen (OtterCNC.app): data in ~/Library/Application Support/OtterCNC; the server's code and
static files in the bundle (sys._MEIPASS). A fresh install starts empty: the bundle carries no
machine profile, positions, calibration, jobs or recordings (the owner's live in the repo, which
is the data root only when run from source).
From source (uv run python studio_main.py): the repo is the data root, as for gserve.py,
unless --data-root PATH names another.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "OtterCNC"  # bundle, window, data folder; the code under tools/ is still "Studio"
BUNDLE_ID = "org.ottercnc.OtterCNC"
MACHINES = ("simulator", "usb")  # the Simulator, or the Shapeoko over USB serial
# What prepare_data_root may copy from a seed folder. The frozen app has no seed folder
# (seed_dir() is None), so nothing of anyone's machine is copied into a new install.
SEED_ITEMS = ("machines", "calibration", "jobs", "positions.json")
DATA_DIRS = ("machines", "jobs", "cam-docs", "logs", "run")
DESKTOP = Path(__file__).resolve().parent.parent
REPO = DESKTOP.parent


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def code_dir() -> Path:
    """The server's code (gserve.py, studio/, twin/, models/)."""
    return Path(sys._MEIPASS) if frozen() else REPO / "tools"  # type: ignore[attr-defined]


def seed_dir() -> Path | None:
    """Where first-run data is copied from: nowhere for the app (a new install starts clean);
    from source the repo is the data root already."""
    return None if frozen() else REPO


def platform_data_root(platform: str = sys.platform, env: dict | None = None, home: Path | None = None) -> Path:
    """macOS ~/Library/Application Support/OtterCNC; Windows %APPDATA%\\OtterCNC; Linux and the
    rest $XDG_DATA_HOME/OtterCNC, else ~/.local/share/OtterCNC."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    if platform == "darwin":
        return home / "Library" / "Application Support" / APP_NAME
    if platform == "win32":
        base = env.get("APPDATA")
        return (Path(base) if base else home / "AppData" / "Roaming") / APP_NAME
    xdg = env.get("XDG_DATA_HOME", "")
    return (Path(xdg) if xdg and Path(xdg).is_absolute() else home / ".local" / "share") / APP_NAME


def portd_available(platform: str = sys.platform) -> bool:
    """portd needs Unix sockets, flock and a double fork: macOS and Linux only."""
    return platform != "win32"


def default_data_root() -> Path:
    return platform_data_root() if frozen() else REPO


@dataclass(frozen=True)
class Settings:
    machine: str = "simulator"
    first_run_done: bool = False
    portd: bool = portd_available()  # real machine: the port lives in portd (survives an app crash)
    portd_idle_close_s: float = 600.0
    update_check: bool = True  # on start, ask www.ottercnc.org/latest.json for a newer build

    @staticmethod
    def load(root: Path) -> "Settings":
        try:
            raw = json.loads((root / "settings.json").read_text())
        except (OSError, ValueError):
            return Settings()
        if not isinstance(raw, dict):
            return Settings()
        machine = raw.get("machine") if raw.get("machine") in MACHINES else "simulator"
        idle = raw.get("portd_idle_close_s", 600.0)
        idle = float(idle) if isinstance(idle, (int, float)) and not isinstance(idle, bool) and idle >= 0 else 600.0
        return Settings(machine=machine, first_run_done=raw.get("first_run_done") is True,
                        portd=raw.get("portd", True) is not False and portd_available(),
                        portd_idle_close_s=idle, update_check=raw.get("update_check", True) is not False)

    def with_(self, **kw) -> "Settings":
        return Settings(**{**self.__dict__, **kw})

    def save(self, root: Path) -> None:
        write_json_atomic(root / "settings.json", self.__dict__)


def write_json_atomic(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, indent=1)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def prepare_data_root(root: Path, seed: Path | None) -> list[str]:
    """Create the data folders; copy each seed item that is missing (never overwrite the
    user's data). Returns what was seeded."""
    root.mkdir(parents=True, exist_ok=True)
    for d in DATA_DIRS:
        (root / d).mkdir(exist_ok=True)
    os.chmod(root / "run", 0o700)  # portd's socket directory
    seeded = []
    if seed is None or seed.resolve() == root.resolve():
        return seeded
    for item in SEED_ITEMS:
        src, dst = seed / item, root / item
        if not src.exists():
            continue
        if src.is_dir():
            if dst.exists() and any(dst.iterdir()):
                continue
            shutil.copytree(src, dst, dirs_exist_ok=True)
        elif dst.exists():
            continue
        else:
            shutil.copy2(src, dst)
        seeded.append(item)
    return seeded


def server_argv(settings: Settings, ideal: bool = False, portd: bool | None = None) -> list[str]:
    """gserve.start() arguments for the chosen machine, on any free port."""
    argv = ["--port", "0"]
    use_portd = (settings.portd if portd is None else portd) and portd_available()
    if settings.machine == "simulator":
        argv += ["--sim"] + (["--ideal"] if ideal else [])
        if portd and portd_available():  # the simulator runs in-process unless asked (tests of portd's client-loss STOP)
            argv += ["--portd", "--portd-idle-close", str(settings.portd_idle_close_s)]
    else:
        argv += ["--real-port-ok"]
        if use_portd:
            argv += ["--portd", "--portd-idle-close", str(settings.portd_idle_close_s)]
    return argv
