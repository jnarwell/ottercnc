"""Read-only Haas adapter: MTConnect (HTTP GET /probe, /current) and MDC (Setting 143 Q-commands).

    r = HaasReader("192.168.1.50")             # MTConnect on 8082, MDC on 5051 by default
    found = r.probe()                           # which services answer; if none, what to change
    r.snapshot()  r.tool_table()  r.work_offsets()  r.identity()
    HaasController(r).status()                  # controllers.base.Controller, read side only

There is no write path. Every byte that leaves goes through one of two functions:
  _Mdc._wire(bytes)  refuses anything haas_proto.is_read_query rejects (only ?Q100 ?Q101 ?Q102
                     ?Q104 ?Q500 and ?Q600 <var>; never ?E, which writes a variable);
  _http_get(path)    GET only, and only /probe and /current.
HaasController.send() and .realtime() refuse: Studio cannot move, stop or change a Haas.
test_haas_adapter.py drives every public method against the simulator and checks every byte.

  uv run python -m controllers.haas capture <ip> out.json [--mtc-port N] [--mdc-port N]
records the control's replies (reads only) for the simulator to replay (haas_sim --capture).
"""
from __future__ import annotations

import datetime as dt
import http.client
import json
import socket
import sys
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from types import MappingProxyType

from controllers import haas_proto as HP
from controllers.base import Capabilities, Controller, LineRefused, StatusReport

MTC_PATHS = ("/probe", "/current")
MM_PER_INCH = 25.4
MDC_GAP_S = 0.02  # between Q600 reads: many back-to-back reads have made controls drop the socket [L]

ENABLE_HELP = {
    "mdc": "On the Haas: Setting 143 (Machine Data Collect) = 5051, then press WRITE/ENTER",
    "mtconnect": "On the Haas: Settings > Network > MTConnect: on, port 8082",
}


class HaasError(RuntimeError):
    pass


class ReadOnly(LineRefused):
    """Studio only reads from a Haas."""


# ---------------------------------------------------------------- the two wires
def _http_get(host: str, port: int, path: str, timeout: float) -> str:
    if path not in MTC_PATHS:
        raise ReadOnly(f"MTConnect path {path!r} is not one this adapter reads")
    c = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        c.request("GET", path, headers={"Accept": "text/xml"})
        r = c.getresponse()
        body = r.read().decode("utf-8", "replace")
        if r.status != 200:
            raise HaasError(f"MTConnect {path}: HTTP {r.status}")
        return body
    finally:
        c.close()


class _Mdc:
    """One MDC connection. ask() is the only way out, and _wire() the only send."""

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self.sock: socket.socket | None = None
        self.buf = b""
        self.lock = threading.Lock()

    def _connect(self) -> None:
        if self.sock is None:
            self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            self.buf = b""

    def _wire(self, b: bytes) -> None:
        if not HP.is_read_query(b):
            raise ReadOnly(f"refused to send {b!r}: not a read query")
        self.sock.sendall(b)

    def _drain(self) -> None:
        """Replies meant for another client (the control sends every reply to every connection)."""
        self.sock.setblocking(False)
        try:
            while True:
                if not self.sock.recv(4096):
                    break
        except (BlockingIOError, InterruptedError):
            pass
        finally:
            self.sock.settimeout(self.timeout)
        self.buf = b""

    def _line(self) -> bytes:
        end = time.monotonic() + self.timeout
        while b"\n" not in self.buf:
            if time.monotonic() > end:
                raise HaasError(f"MDC {self.host}:{self.port}: no reply")
            chunk = self.sock.recv(4096)
            if not chunk:
                raise HaasError(f"MDC {self.host}:{self.port}: closed the connection")
            self.buf += chunk
        line, _, self.buf = self.buf.partition(b"\n")
        return line + b"\n"

    def ask(self, q: int, var: int | None = None) -> HP.Reply:
        b = HP.query(q, var)
        with self.lock:
            try:
                self._connect()
                self._drain()
                self._wire(b)
                raw = self._line()
            except OSError as exc:
                self.close()
                raise HaasError(f"MDC {self.host}:{self.port}: {exc}") from exc
            except HaasError:
                self.close()
                raise
        return HP.parse(HP.unframe(raw))

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            finally:
                self.sock = None


# ---------------------------------------------------------------- MTConnect parsing
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_current(xml: str) -> dict[str, ET.Element]:
    root = ET.fromstring(xml)
    return {e.get("dataItemId"): e for e in root.iter() if e.get("dataItemId")}


def parse_probe(xml: str) -> dict:
    root = ET.fromstring(xml)
    desc = next((e for e in root.iter() if _local(e.tag) == "Description"), None)
    ids = {e.get("id") for e in root.iter() if _local(e.tag) == "DataItem"}
    d = dict(desc.attrib) if desc is not None else {}
    return {"manufacturer": d.get("manufacturer", ""), "model": d.get("model", ""),
            "serial": d.get("serialNumber", ""), "software": d.get("softwareVersion", "").removeprefix("REL-"),
            "items": sorted(i for i in ids if i)}


def _text(items: dict, key: str) -> str | None:
    e = items.get(key)
    if e is None:
        return None
    t = "".join(e.itertext()).strip()
    return None if t in ("", "UNAVAILABLE") else t


def _floats(s: str | None) -> list[float | None]:
    out = []
    for x in (s or "").split(","):
        x = x.strip()
        try:
            out.append(float(x))
        except ValueError:
            out.append(None)
    return out


def _alarms(items: dict) -> list[dict]:
    e = items.get("aalarms")
    if e is None:
        return []
    out = [{"code": int(a.get("alarmNumber") or 0), "text": " ".join("".join(a.itertext()).split())}
           for a in e.iter() if _local(a.tag) == "Alarm"]
    return out


STATE = {"ACTIVE": "Run", "INTERRUPTED": "Hold", "FEED_HOLD": "Hold", "STOPPED": "Idle", "READY": "Idle",
         "PROGRAM_STOPPED": "Idle", "PROGRAM_COMPLETED": "Idle", "BUSY": "Run", "IDLE": "Idle",
         "FEED HOLD": "Hold", "DOOR HOLD": "Hold", "SINGLE BLOCK STOP": "Hold", "ALARM ON": "Alarm"}


# ---------------------------------------------------------------- the reader
@dataclass(frozen=True)
class Found:
    mtconnect: bool
    mdc: bool
    mtc_error: str
    mdc_error: str

    @property
    def ok(self) -> bool:
        return self.mtconnect or self.mdc

    def message(self, host: str) -> str:
        if self.mtconnect and self.mdc:
            return "MTConnect and MDC answer"
        if self.ok:
            missing = "mdc" if self.mtconnect else "mtconnect"
            return f"{'MTConnect' if self.mtconnect else 'MDC'} answers. For more: {ENABLE_HELP[missing]}"
        unreachable = all(("timed out" in e or "No route" in e or "unreachable" in e)
                          for e in (self.mtc_error, self.mdc_error))
        if unreachable:
            return (f"Nothing at {host}. Check the IP on the Haas (Settings > Network) "
                    "and that this computer is on the same network")
        return f"The Haas at {host} did not answer. {ENABLE_HELP['mdc']}; {ENABLE_HELP['mtconnect']}"

    def public(self, host: str) -> dict:
        return {"ok": self.ok, "mtconnect": self.mtconnect, "mdc": self.mdc, "message": self.message(host),
                "errors": {"mtconnect": self.mtc_error, "mdc": self.mdc_error}}


class HaasReader:
    def __init__(self, host: str, mtc_port: int = HP.MTC_DEFAULT_PORT, mdc_port: int = HP.MDC_DEFAULT_PORT,
                 timeout: float = 3.0, gap_s: float = MDC_GAP_S) -> None:
        host = str(host).strip()
        if not host or any(c in host for c in "/ @?#"):
            raise HaasError(f"not an address: {host!r}")
        self.host, self.mtc_port, self.mdc_port, self.timeout, self.gap_s = host, int(mtc_port), int(mdc_port), timeout, gap_s
        self.mdc = _Mdc(host, self.mdc_port, timeout)
        self.found: Found | None = None
        self._units: str | None = None

    # ---- discovery: MTConnect first, then MDC
    def probe(self) -> Found:
        mt_err = md_err = ""
        mt = md = False
        try:
            parse_probe(self._get("/probe"))
            mt = True
        except (OSError, HaasError, ET.ParseError) as exc:
            mt_err = str(exc) or type(exc).__name__
        try:
            md = self.mdc.ask(100).ok
            if not md:
                md_err = "MDC answered but not Q100"
        except (OSError, HaasError) as exc:
            md_err = str(exc) or type(exc).__name__
        self.found = Found(mt, md, mt_err, md_err)
        return self.found

    def _need(self) -> Found:
        f = self.found or self.probe()
        if not f.ok:
            raise HaasError(f.message(self.host))
        return f

    def _get(self, path: str) -> str:
        return _http_get(self.host, self.mtc_port, path, self.timeout)

    def _var(self, n: int) -> float | None:
        v = HP.parse_macro(self.mdc.ask(600, n))
        if self.gap_s:
            time.sleep(self.gap_s)
        return v

    # ---- reads
    def identity(self) -> dict:
        f = self._need()
        out = {"manufacturer": "Haas", "model": "", "serial": "", "software": "", "source": []}
        if f.mtconnect:
            p = parse_probe(self._get("/probe"))
            out.update({k: p[k] for k in ("model", "serial", "software") if p[k]})
            out["source"].append("mtconnect")
        if f.mdc:
            for q, key, fn in ((100, "serial", HP.parse_serial), (101, "software", HP.parse_software),
                               (102, "model", HP.parse_model)):
                v = fn(self.mdc.ask(q))
                if v and not out[key]:
                    out[key] = v
            out["source"].append("mdc")
        return out

    def units(self) -> str:
        """What MDC variables are in: 'inch' or 'mm'. Cross-checked against MTConnect (always mm)
        when both answer; else Setting 9 (#20009, coding ASSUMED 0 = inch)."""
        if self._units:
            return self._units
        f = self._need()
        if not f.mdc:
            self._units = "mm"
            return self._units
        if f.mtconnect:
            items = parse_current(self._get("/current"))
            for g in HP.WORK_OFFSETS:
                mt = _floats(_text(items, g.lower()))
                if mt and mt[0] and abs(mt[0]) > 1.0:
                    md = self._var(HP.work_offset_vars(g)[0])
                    if md:
                        self._units = "inch" if abs(md * MM_PER_INCH - mt[0]) < abs(md - mt[0]) else "mm"
                        return self._units
        s9 = self._var(HP.SETTING_BASE + HP.SETTING_UNITS)
        self._units = "inch" if s9 == 0 else "mm"
        return self._units

    def _mm(self, v: float | None) -> float | None:
        if v is None:
            return None
        return round(v * MM_PER_INCH, 4) if self.units() == "inch" else round(v, 4)

    def snapshot(self) -> dict:
        """State now: execution, program, parts, alarms, machine position (mm), rpm, load %, tool."""
        f = self._need()
        out = {"t": time.time(), "execution": None, "state": "Idle", "program": None, "parts": None, "alarms": [],
               "mode": None, "machine_mm": None, "rpm": None, "load_pct": None, "tool": None, "source": {}}
        if f.mtconnect:
            items = parse_current(self._get("/current"))
            exe = _text(items, "rstat")
            pos = _floats(_text(items, "xyzact"))
            pockets = _floats(_text(items, "pocket"))
            out.update(execution=exe, program=_text(items, "ncprog"), mode=_text(items, "mode"),
                       alarms=_alarms(items), rpm=_floats(_text(items, "sspeed"))[0],
                       machine_mm=tuple(pos[:3]) if len(pos) >= 3 and None not in pos[:3] else None)
            parts = _text(items, "m30c1")
            out["parts"] = int(float(parts)) if parts and parts.replace(".", "").isdigit() else None
            if 0.0 in pockets:
                out["tool"] = pockets.index(0.0) + 1
            out["source"]["position"] = "mtconnect"
        if f.mdc:
            st = HP.parse_status(self.mdc.ask(500))
            out["execution"] = out["execution"] or st.get("status")
            out["program"] = out["program"] or st.get("program")
            if out["parts"] is None:
                out["parts"] = st.get("parts")
            if out["mode"] is None:
                out["mode"] = HP.parse_mode(self.mdc.ask(104))
            out["load_pct"] = self._var(HP.SPINDLE_LOAD)
            out["source"]["load"] = "mdc #1098"
            if out["tool"] is None:
                t = self._var(HP.TOOL_IN_SPINDLE)
                out["tool"] = int(t) if t else None
            if out["rpm"] is None:
                out["rpm"] = self._var(HP.SPINDLE_RPM)
            if out["machine_mm"] is None:
                xyz = [self._mm(self._var(v)) for v in HP.POS_MACHINE]  # None while moving [M]
                out["machine_mm"] = tuple(xyz) if None not in xyz else None
                out["source"]["position"] = "mdc"
        exe = (out["execution"] or "").upper()
        out["state"] = "Alarm" if out["alarms"] else STATE.get(exe, "Idle")
        return out

    def travel_mm(self) -> dict | None:
        f = self._need()
        if not f.mtconnect:
            return None
        items = parse_current(self._get("/current"))
        hi, lo = _floats(_text(items, "linearposlimit")), _floats(_text(items, "linearneglimit"))
        out = {}
        for i, a in enumerate("xyz"):
            if i < len(hi) and i < len(lo) and hi[i] is not None and lo[i] is not None:
                out[a] = round(hi[i] - lo[i], 3)
        return out or None

    def max_rpm(self) -> float | None:
        if not self._need().mtconnect:
            return None
        items = parse_current(self._get("/current"))
        v = _floats(_text(items, "maxpurchspindlesp"))[0]
        return v if v and v > 0 else None

    def tool_table(self, count: int = 24) -> dict[int, dict]:
        """{tool: {length_mm, length_wear_mm, diameter_mm, diameter_wear_mm}} for tools with a length
        or a diameter. MTConnect lists when it answers (one request), else MDC #2001.. (4 per tool)."""
        f = self._need()
        rows: dict[int, dict] = {}
        if f.mtconnect:
            items = parse_current(self._get("/current"))
            cols = {k: _floats(_text(items, i)) for k, i in (("length_mm", "lengthgeo"), ("length_wear_mm", "lengthwear"),
                                                             ("diameter_mm", "diamgeo"), ("diameter_wear_mm", "diamwear"))}
            n = max((len(v) for v in cols.values()), default=0)
            for t in range(1, n + 1):
                row = {k: (v[t - 1] if t - 1 < len(v) else None) for k, v in cols.items()}
                rows[t] = row
        elif f.mdc:
            for t in range(1, count + 1):
                vs = HP.tool_vars(t)
                rows[t] = {"length_mm": self._mm(self._var(vs["length"])),
                           "length_wear_mm": self._mm(self._var(vs["length_wear"])),
                           "diameter_mm": self._mm(self._var(vs["diameter"])),
                           "diameter_wear_mm": self._mm(self._var(vs["diameter_wear"]))}
        return {t: r for t, r in rows.items() if (r.get("length_mm") or r.get("diameter_mm"))}

    def work_offsets(self) -> dict[str, list]:
        f = self._need()
        out = {}
        if f.mtconnect:
            items = parse_current(self._get("/current"))
            for g in HP.WORK_OFFSETS:
                v = _floats(_text(items, g.lower()))
                if len(v) >= 3:
                    out[g] = v[:3]
        if not out and f.mdc:
            for g in HP.WORK_OFFSETS:
                out[g] = [self._mm(self._var(v)) for v in HP.work_offset_vars(g)[:3]]
        return out

    def close(self) -> None:
        self.mdc.close()


# ---------------------------------------------------------------- the Controller (read side)
CAPS = Capabilities(
    family="haas", axes=("X", "Y", "Z"), homing=False, homing_single_axis=False, probing=(), jog=False,
    jog_cancel=False, jog_cancel_flushes_rx=False, overrides=frozenset(), spindle=False, laser_mode=False,
    coolant=(), tool_change="none", buffer_model="line", rx_buffer_bytes=0, planner_blocks=0, max_line_chars=0,
    status_fields=frozenset({"Ln", "FS", "Load", "Prog", "Parts"}), realtime=MappingProxyType({}),
    transports=("mtconnect", "mdc"), critical_alarms=frozenset(), status_in_critical_alarm=True,
    resume_in_hold_decel=False, reset_on_open=False, boots_in_alarm=False, backlash_comp=False,
    extras=MappingProxyType({"read_only": True}))


class HaasController(Controller):
    caps = CAPS

    def __init__(self, reader: HaasReader) -> None:
        self.reader = reader

    def status(self, timeout: float = 2.0) -> StatusReport:
        s = self.reader.snapshot()
        fields = {"Prog": str(s["program"] or ""), "Parts": str(s["parts"] if s["parts"] is not None else ""),
                  "FS": f"0,{s['rpm'] or 0:.0f}", "Load": "" if s["load_pct"] is None else f"{s['load_pct']:.1f}",
                  "Exec": str(s["execution"] or "")}
        sub = s["alarms"][0]["code"] if s["alarms"] else None
        return StatusReport(s["state"], sub, s["machine_mm"], None, None, MappingProxyType(fields), json.dumps(s, default=str))

    def send(self, line: str, timeout: float = 15.0) -> str:
        raise ReadOnly("Studio only reads from a Haas: run programs at the control")

    def realtime(self, name: str) -> None:
        raise ReadOnly("Studio only reads from a Haas: use the control's buttons")

    def close(self) -> None:
        self.reader.close()


# ---------------------------------------------------------------- capture for replay
CAPTURE_QUERIES = [(100, None), (101, None), (102, None), (104, None), (500, None),
                   (600, HP.SPINDLE_LOAD), (600, HP.SPINDLE_RPM), (600, HP.TOOL_IN_SPINDLE),
                   (600, HP.SETTING_BASE + HP.SETTING_UNITS), *[(600, v) for v in HP.POS_MACHINE],
                   *[(600, v) for v in HP.work_offset_vars("G54")[:3]],
                   *[(600, HP.tool_vars(1)[k]) for k in ("length", "length_wear", "diameter", "diameter_wear")]]


def capture(host: str, mtc_port: int = HP.MTC_DEFAULT_PORT, mdc_port: int = HP.MDC_DEFAULT_PORT) -> dict:
    """Read-only recording of a real control's replies, raw, for haas_sim --capture."""
    from controllers.haas_sim import CAPTURE_FORMAT
    r = HaasReader(host, mtc_port, mdc_port)
    f = r.probe()
    out = {"format": CAPTURE_FORMAT, "taken": dt.datetime.now().isoformat(timespec="seconds"),
           "found": f.public(host), "mdc": {}, "mtconnect": {}}
    if f.mtconnect:
        for p in MTC_PATHS:
            out["mtconnect"][p] = r._get(p)
    if f.mdc:
        m = r.mdc
        for q, var in CAPTURE_QUERIES:
            b = HP.query(q, var)
            with m.lock:
                m._connect()
                m._drain()
                m._wire(b)
                out["mdc"][b.decode().strip()] = m._line().decode("latin-1")
            time.sleep(MDC_GAP_S)
    r.close()
    return out


def main(argv: list[str]) -> None:
    if len(argv) < 3 or argv[0] != "capture":
        raise SystemExit("usage: python -m controllers.haas capture <ip> out.json [--mtc-port N] [--mdc-port N]")
    def opt(n, d):
        return int(argv[argv.index(n) + 1]) if n in argv else d
    data = capture(argv[1], opt("--mtc-port", HP.MTC_DEFAULT_PORT), opt("--mdc-port", HP.MDC_DEFAULT_PORT))
    with open(argv[2], "w") as fh:
        json.dump(data, fh, indent=1)
    print(f"{argv[2]}: {len(data['mdc'])} MDC replies, {len(data['mtconnect'])} MTConnect pages; {data['found']['message']}")


if __name__ == "__main__":
    main(sys.argv[1:])
