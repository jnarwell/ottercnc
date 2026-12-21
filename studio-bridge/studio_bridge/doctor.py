"""`studio-bridge doctor`: every check a first user (or support) needs, each with a fix.

Checks: python, linuxcnc module, LinuxCNC running, version series, INI found and parsed,
kinematics, units, GUI/deployment/mode, f-error limits (the gate above watch), integration
ceiling, config and program folders writable, HAL files readable, port and the bridge answering,
LAN address and firewall hint, clock sync, optional mDNS, update check. Failures in
docs/linuxcnc/TROUBLESHOOTING.md are keyed by the same ids.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from . import DEFAULT_PORT, VERSION
from .config import Config
from .control import Bridge
from .discover import python_info

OK, WARN, FAIL = "ok", "warn", "fail"


def _c(cid: str, status: str, message: str, fix: str = "") -> Dict[str, str]:
    return {"id": cid, "status": status, "message": message, "fix": fix}


def check_update(url: Optional[str], timeout: float = 4.0) -> Dict[str, str]:
    """Reads {"latest": "x.y.z", "url": ..., "notes": ...} from the configured update_url. Never
    installs anything: telling is the whole job (no auto-update on a machine controller)."""
    if not url:
        return _c("update", OK, f"bridge {VERSION}; no update source configured",
                  "Studio tells you when it ships a newer bridge; or set update_url in config.json")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 - owner-configured URL
            info = json.loads(r.read(65536))
    except Exception as exc:  # noqa: BLE001
        return _c("update", WARN, f"could not check for updates at {url}: {exc}")
    latest = str(info.get("latest", ""))
    if latest and _vt(latest) > _vt(VERSION):
        return _c("update", WARN, f"bridge {latest} is available (this is {VERSION})",
                  f"re-run the installer: {info.get('url', url)}")
    return _c("update", OK, f"bridge {VERSION} is current")


def _vt(v: str) -> tuple:
    out = []
    for p in v.split("."):
        n = "".join(ch for ch in p if ch.isdigit())
        out.append(int(n) if n else 0)
    return tuple(out)


def clock_check(run: Callable[..., Any] = subprocess.run) -> Dict[str, str]:
    if shutil.which("timedatectl"):
        try:
            out = run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"], capture_output=True,
                      text=True, timeout=3).stdout.strip()
        except Exception:  # noqa: BLE001
            out = ""
        if out == "yes":
            return _c("clock", OK, "system clock is NTP-synchronised")
        if out == "no":
            return _c("clock", WARN, "system clock is not NTP-synchronised: recordings from this machine and "
                                     "Studio will not line up exactly", "sudo timedatectl set-ntp true")
    return _c("clock", WARN, "could not tell whether the clock is synchronised",
              "Studio measures the offset when it connects and shows it")


def run_checks(bridge: Bridge, cfg: Dict[str, Any], port: int = DEFAULT_PORT,
               config_root: Optional[str] = None) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    py = python_info()
    out.append(_c("python", OK if py["ok"] else FAIL, f"Python {py['version']} ({py['executable']})",
                  "" if py["ok"] else "the bridge needs Python 3.9+; LinuxCNC 2.9 provides it (Debian 11/12)"))
    up = bridge.poll()
    if bridge.version.get("source") == "not checked":
        from .discover import linuxcnc_version
        bridge.version = linuxcnc_version(None)
    v = bridge.version
    if not up and "not importable" in bridge.down_reason:
        out.append(_c("module", FAIL, bridge.down_reason,
                      "install with the system Python LinuxCNC uses, in a venv made with --system-site-packages "
                      "(the installer does this). LinuxCNC 2.8 on Debian 10 is Python 2.7 only: upgrade to 2.9"))
    else:
        out.append(_c("module", OK, "linuxcnc Python module imports"))
    if up:
        out.append(_c("running", OK, "LinuxCNC is running and answering stat"))
    else:
        out.append(_c("running", FAIL if "not importable" not in bridge.down_reason else WARN,
                      bridge.down_reason or "LinuxCNC is not running", "start LinuxCNC (any GUI); the bridge attaches "
                                                                       "by itself and re-attaches after restarts"))
    ser = v.get("series")
    if ser in ("2.9", "2.10"):
        out.append(_c("version", OK, f"LinuxCNC {v.get('version')} (series {ser}, from {v.get('source')})"))
    elif ser == "2.8":
        out.append(_c("version", WARN, f"LinuxCNC {v.get('version')}: 2.8 works only if its Python module is "
                                       "Python 3", "2.9 is the supported series"))
    elif ser:
        out.append(_c("version", WARN, f"LinuxCNC {v.get('version')}: untested series {ser}"))
    else:
        out.append(_c("version", WARN, f"LinuxCNC version unknown ({v.get('source')})"))
    m = bridge.machine
    if m is None:
        try:
            m = bridge.describe_offline()
        except Exception as exc:  # noqa: BLE001
            out.append(_c("ini", FAIL, f"INI could not be read: {exc}", "pass --ini /path/to/your.ini"))
            m = None
    if m is None and not any(c["id"] == "ini" for c in out):
        out.append(_c("ini", FAIL, "no INI: LinuxCNC is not running and no --ini given",
                      "start LinuxCNC, or: studio-bridge doctor --ini ~/linuxcnc/configs/<machine>/<machine>.ini"))
    if m is not None:
        out.extend(_machine_checks(m, bridge))
    out.extend(_local_checks(cfg, m, port, config_root))
    out.append(clock_check())
    try:
        import zeroconf  # type: ignore  # noqa: F401
        out.append(_c("mdns", OK, "zeroconf installed: Studio finds this bridge by itself"))
    except ImportError:
        out.append(_c("mdns", WARN, "zeroconf not installed: Studio finds the bridge by UDP broadcast or host:port",
                      "~/.local/share/studio-bridge/venv/bin/pip install zeroconf"))
    out.append(check_update(cfg.get("update_url")))
    return out


def _machine_checks(m: Dict[str, Any], bridge: Bridge) -> List[Dict[str, str]]:
    out = []
    w = m["warnings"]
    out.append(_c("ini", WARN if w else OK, f"INI {m['ini_path']} parsed" + (f"; {len(w)} warnings: " + "; ".join(w[:3]) if w else ""),
                  "" if not w else "the warnings name the lines to fix"))
    km = m["kinematics"]
    gan = ", ".join(f"{a} on joints {js}" for a, js in km["gantry"].items())
    if km["flags"]:
        out.append(_c("kinematics", WARN, f"{km['module']} {km['coordinates']}: " + "; ".join(km["flags"])))
    else:
        out.append(_c("kinematics", OK, f"{km['module']} coordinates={km['coordinates']}, {km['joints']} joints"
                      + (f"; gantry: {gan}" if gan else "")))
    out.append(_c("units", OK, f"machine units {m['units']['machine']} (Studio sees mm; converted here)"))
    out.append(_c("gui", OK, f"GUI {m['gui']['name']}; deployment {m['deployment']['kind']}; "
                             f"{m['mode']['kind']} ({'; '.join(m['mode']['evidence'])})"))
    if m["deployment"]["kind"] == "pathpilot":
        out.append(_c("pathpilot", WARN, "PathPilot: its own UI owns the sliders and may reset feed override; "
                                         "Studio yields whenever that happens", "see TROUBLESHOOTING.md, PathPilot"))
    ce = bridge.ceiling()
    out.append(_c("ceiling", OK, f"integration ceiling: {ce['level']} ({'; '.join(ce['why'])})",
                  "studio-bridge allow override|full raises the ceiling on this computer" if ce["level"] == "watch" else ""))
    if m["mode"]["kind"] == "real" and not m["ferror_limits_set"]:
        out.append(_c("ferror", WARN, "some joints have no FERROR in the INI: Studio stays watch-only",
                      "set [JOINT_n] FERROR (and MIN_FERROR) for every joint"))
    tt = m["tool_table"]
    if tt["path"] and not tt["readable"]:
        out.append(_c("tooltable", WARN, f"tool table {tt['path']} not readable"))
    elif tt["path"]:
        out.append(_c("tooltable", OK if not tt["bad_lines"] else WARN,
                      f"tool table: {len(tt['tools'])} tools" + (f", {tt['bad_lines']} unreadable lines" if tt["bad_lines"] else "")))
    return out


def _local_checks(cfg: Dict[str, Any], m: Optional[Dict[str, Any]], port: int,
                  config_root: Optional[str]) -> List[Dict[str, str]]:
    out = []
    root = config_root or Config().root
    try:
        os.makedirs(root, mode=0o700, exist_ok=True)
        probe = os.path.join(root, ".doctor")
        with open(probe, "w") as f:
            f.write("ok")
        os.unlink(probe)
        mode = oct(os.stat(root).st_mode & 0o777)
        out.append(_c("config", OK if mode == "0o700" else WARN, f"config folder {root} writable (mode {mode[2:]})",
                      "" if mode == "0o700" else f"chmod 700 {root}"))
    except OSError as exc:
        out.append(_c("config", FAIL, f"config folder {root} not writable: {exc}", f"check ownership of {root}"))
    unread = [h["name"] for h in (m or {}).get("hal_files", []) if not h["readable"]]
    if unread:
        out.append(_c("hal", WARN, "HAL files not readable: " + ", ".join(unread),
                      "run the bridge as the user who runs LinuxCNC"))
    ans = _health(port)
    if ans is None:
        busy = _port_busy(port)
        out.append(_c("port", WARN if not busy else FAIL,
                      f"bridge not answering on port {port}" + (" and something else holds the port" if busy else ""),
                      "start it: studio-bridge serve (or systemctl --user start studio-bridge)" if not busy
                      else f"pick another port: studio-bridge serve --port {port + 10}"))
    else:
        out.append(_c("port", OK, f"bridge answering on port {port} (LinuxCNC {'up' if ans['linuxcnc']['up'] else 'down'})"))
    ip = _lan()
    fw = _firewall()
    out.append(_c("network", OK if ip != "127.0.0.1" else WARN, f"LAN address {ip}; Studio connects to {ip}:{port}" + fw[0],
                  fw[1] or ("" if ip != "127.0.0.1" else "no LAN address: check the network cable / Wi-Fi")))
    return out


def _health(port: int) -> Optional[Dict[str, Any]]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:  # noqa: S310
            return json.loads(r.read())
    except Exception:  # noqa: BLE001
        return None


def _port_busy(port: int) -> bool:
    s = socket.socket()
    try:
        s.bind(("0.0.0.0", port))
        return False
    except OSError:
        return True
    finally:
        s.close()


def _lan() -> str:
    from .server import _lan_ip
    return _lan_ip()


def _firewall() -> tuple:
    if shutil.which("ufw"):
        try:
            st = subprocess.run(["ufw", "status"], capture_output=True, text=True, timeout=3).stdout
        except Exception:  # noqa: BLE001
            st = ""
        if "Status: active" in st:
            return ("; ufw firewall is active", "sudo ufw allow 7781/tcp && sudo ufw allow 7782/udp")
    return ("", "")


def render(checks: List[Dict[str, str]]) -> str:
    mark = {OK: "  ok ", WARN: " warn", FAIL: " FAIL"}
    lines = [f"studio-bridge {VERSION} doctor  ({time.strftime('%Y-%m-%d %H:%M:%S')})"]
    for c in checks:
        lines.append(f"[{mark[c['status']]}] {c['id']:<11} {c['message']}")
        if c["fix"] and c["status"] != OK:
            lines.append(f"{'':20}-> {c['fix']}")
    n_fail = sum(c["status"] == FAIL for c in checks)
    n_warn = sum(c["status"] == WARN for c in checks)
    lines.append(f"{n_fail} failed, {n_warn} warnings" if n_fail or n_warn else "all good")
    return "\n".join(lines)
