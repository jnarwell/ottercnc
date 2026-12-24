"""Finding machines: USB serial controllers (Grbl / grblHAL / FluidNC), LinuxCNC bridges by address,
the built-in simulator.

Serial probing is READ-ONLY and refuses to touch a port anything else holds:
  - a port this server's own link has open, or one held by Studio's port holder (portd) or another
    Studio server, is reported "in use by Studio's port holder" and never opened;
  - a port held by any other program (lsof on macOS / Linux) is reported "in use by <program>";
  - on a --sim server, physical ports are listed but never opened (a simulator never touches hardware);
  - an unheld port is opened with DTR and RTS low (no reset line toggled where the OS allows it),
    read for the welcome banner, sent "$I" (build info: no motion, no reset, no settings change),
    read again, and closed. Never Ctrl-X, never "$H", never a motion word.
Extra device paths to probe (test fakes, a pty) come from STUDIO_DISCOVER_EXTRA (os.pathsep-separated).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

PROBE_READ_S = 1.2
VER = re.compile(r"\[VER:([^:\]]*)")
BANNER = re.compile(r"^(Grbl\S*\s+\S+.*|GrblHAL.*)$", re.M)
STUDIO_HOLDERS = ("portd", "gserve", "studio")
SKIP_NAMES = ("bluetooth", "debug-console", "wlan-debug")


@dataclass(frozen=True)
class Port:
    device: str
    description: str
    usb: bool
    extra: bool = False


def list_serial() -> list[Port]:
    """USB serial ports from pyserial (cross-platform, opens nothing) plus STUDIO_DISCOVER_EXTRA."""
    out: list[Port] = []
    try:
        from serial.tools import list_ports
        for p in list_ports.comports():
            name = (p.device or "").lower()
            if any(s in name for s in SKIP_NAMES):
                continue
            if sys.platform == "darwin" and name.startswith("/dev/tty."):
                continue  # macOS lists each device twice; the cu.* side is the one to use
            out.append(Port(p.device, p.description or "", p.vid is not None))
    except ImportError:
        pass
    for dev in (os.environ.get("STUDIO_DISCOVER_EXTRA") or "").split(os.pathsep):
        if dev:
            out.append(Port(dev, "extra (STUDIO_DISCOVER_EXTRA)", False, True))
    return out


def holders(device: str) -> list[dict] | None:
    """Processes holding the device open ({pid, command}), [] if none, None if this OS can't tell."""
    if not shutil.which("lsof"):
        return None
    try:
        r = subprocess.run(["lsof", "-Fpc", "--", device], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    out, cur = [], {}
    for line in r.stdout.splitlines():
        if line.startswith("p"):
            cur = {"pid": int(line[1:]), "command": ""}
            out.append(cur)
        elif line.startswith("c") and cur:
            cur["command"] = line[1:]
    for h in out:
        h["args"] = _args(h["pid"])
    return [h for h in out if h["pid"] != os.getpid()] if out else []


def _args(pid: int) -> str:
    try:
        r = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=2)
        return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def own_port(app) -> str | None:
    """The device this server's own link has open, if any (never probe it)."""
    link = getattr(getattr(app, "svc", None), "link", None)
    for obj in (link, getattr(link, "transport", None), getattr(link, "t", None)):
        for attr in ("port", "device", "path"):
            v = getattr(obj, attr, None) if obj is not None else None
            if isinstance(v, str) and v.startswith(("/dev/", "COM")):
                return v
    return None


def portd_running() -> bool:
    try:
        from portd import default_sock
    except ImportError:
        return False
    return default_sock(False).exists()


def parse_info(text: str) -> dict:
    """Firmware family and version from what a Grbl-family controller printed."""
    fam, ver, banner = None, None, None
    m = BANNER.search(text)
    if m:
        banner = m.group(1).strip()
    vm = VER.search(text)
    if vm:
        ver = vm.group(1).strip()
    low = text.lower()
    if "fluidnc" in low:
        fam = "fluidnc"
    elif "grblhal" in low or "[firmware:grblhal" in low or "$help" in low:
        fam = "grblhal"
    elif banner or ver:
        fam = "grbl11"
    return {"family": fam, "version": ver, "banner": banner}


def probe_serial(device: str, baud: int = 115200, read_s: float = PROBE_READ_S, opener=None) -> dict:
    """Open, read, send "$I", read, close. Returns {ok, family, version, banner, lines | error}."""
    try:
        import serial
    except ImportError:
        return {"ok": False, "error": "pyserial is not installed"}
    s = opener() if opener else serial.Serial()
    try:
        s.port, s.baudrate, s.timeout = device, baud, 0.1
        try:
            s.dtr = False  # keep the reset line where it is (Arduino-style boards reset on DTR)
            s.rts = False
        except (OSError, ValueError, serial.SerialException):
            pass
        s.open()
        text = _read_for(s, read_s / 2)
        s.write(b"$I\n")
        text += _read_for(s, read_s, until=b"ok")
    except (OSError, serial.SerialException) as exc:
        return {"ok": False, "error": f"could not open: {exc}"}
    finally:
        try:
            s.close()
        except Exception:  # noqa: BLE001 - closing a half-open port
            pass
    info = parse_info(text)
    lines = [ln for ln in text.splitlines() if ln.strip()][:12]
    if not info["family"]:
        return {"ok": False, "error": "no Grbl, grblHAL or FluidNC answer", "lines": lines}
    return {"ok": True, **info, "lines": lines}


def _read_for(s, secs: float, until: bytes | None = None) -> str:
    end, buf = time.monotonic() + secs, b""
    while time.monotonic() < end:
        chunk = s.read(256)
        if chunk:
            buf += chunk
            if until and until in buf:
                break
    return buf.decode(errors="replace")


def discover_serial(app, sim: bool) -> list[dict]:
    mine = own_port(app)
    pd = portd_running()
    out = []
    for p in list_serial():
        if not p.usb and not p.extra:
            continue  # Bluetooth audio, debug consoles: never a machine controller
        row = {"device": p.device, "description": p.description, "usb": p.usb}
        if mine and p.device == mine:
            out.append({**row, "status": "in-use", "why": "in use by Studio's port holder (this server's own connection)"})
            continue
        hs = holders(p.device)
        if hs:
            studio = [h for h in hs if any(k in (h["args"] or h["command"]).lower() for k in STUDIO_HOLDERS)]
            why = ("in use by Studio's port holder" if studio
                   else f"in use by {hs[0]['command'] or 'another program'} (pid {hs[0]['pid']})")
            out.append({**row, "status": "in-use", "why": why})
            continue
        if sim and not p.extra:
            out.append({**row, "status": "not-probed", "why": "simulator server: physical ports are listed, never opened"})
            continue
        if hs is None and pd and p.usb:
            out.append({**row, "status": "not-probed",
                        "why": "Studio's port holder is running and this computer cannot tell which port it holds"})
            continue
        r = probe_serial(p.device)
        out.append({**row, "status": "found" if r["ok"] else "no-answer", **r})
    return out


from controllers.lcnc_discover import bridge_words  # noqa: E402  one wording for every LinuxCNC check


def probe_bridge(host: str, port: int, timeout: float = 2.0) -> dict:
    """A LinuxCNC studio-bridge at host:port answers GET /health."""
    if not re.match(r"^[A-Za-z0-9.\-:\[\]]{1,253}$", host or "") or not 0 < int(port) < 65536:
        return {"ok": False, "error": "host: a name or IP address; port 1..65535"}
    url = f"http://{host}:{int(port)}/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            import json
            data = json.loads(r.read(65536) or b"{}")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"ok": False, "error": bridge_words(host, port, exc)}
    return {"ok": True, "host": host, "port": int(port), "health": data}


def mdns_available() -> bool:
    """Studio browses mDNS itself (controllers.lcnc_discover) when python-zeroconf is installed; it
    never imports studio_bridge (that runs on the LinuxCNC computer, GPL side of the protocol)."""
    try:
        import zeroconf  # noqa: F401
    except ImportError:
        return False
    return True


def bridges() -> dict:
    """studio-bridges that answer UDP discovery (and mDNS when available) on this network."""
    from controllers.lcnc_discover import discover as lcnc
    try:
        return lcnc(timeout=1.0)
    except OSError as exc:
        return {"bridges": [], "notes": [f"could not look on the network: {exc}"]}


def discover(app, sim: bool) -> dict:
    tw = app.twin.state() if getattr(app, "twin", None) else {}
    machines = []
    try:
        from twin import handle_get
        code, ms = handle_get(app.twin, "/api/machines", {})
        machines = ms if code == 200 and isinstance(ms, list) else []
    except Exception:  # noqa: BLE001 - discovery must answer even if the twin can't
        machines = []
    own = machines[0] if machines else None
    return {
        "serial": discover_serial(app, sim),
        "this_server": {"sim": sim, "machine": own and {k: own.get(k) for k in ("id", "name", "kind", "controller", "travel")},
                        "connected": bool(tw.get("connected"))},
        "network": {"mdns": mdns_available(), "bridges": bridges()["bridges"],
                    "note": "LinuxCNC: run studio-bridge on the LinuxCNC computer; it is listed here, or enter its address"},
        "platform": sys.platform,
        "haas_sim": ({"host": "127.0.0.1", "mtc_port": app.haas_sim.mtc_port, "mdc_port": app.haas_sim.mdc_port}
                     if getattr(app, "haas_sim", None) is not None else None),
    }
