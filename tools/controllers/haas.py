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
import xml.etree.ElementTree as ET  # noqa: F401 - ParseError below
from dataclasses import dataclass
from types import MappingProxyType

from controllers import haas_discover as D
from controllers import haas_mtc as M
from controllers import haas_proto as HP
from controllers.base import Capabilities, Controller, LineRefused, StatusReport

MTC_PATHS = ("/probe", "/current")
MM_PER_INCH = 25.4
MDC_GAP_S = 0.02  # between Q600 reads: many back-to-back reads have made controls drop the socket [L]

ENABLE_HELP = {
    "mdc": "set Setting 143 (Machine Data Collection Port) to 5051",
    "mtconnect": "turn MTConnect on (SETTING > Network > MTConnect, port 8082)",
}
# Where each step comes from (machine_guide.py cites the same pages in full).
ENABLE_SOURCE = {
    "mdc": "Haas, Machine Data Collection - NGC (haascnc.com): 'Set Setting 143 Machine Data Collect port to 5051'",
    "mtconnect": "MachineMetrics, Haas Next Gen Control guide: Network > MTConnect, MTConnect ON, port 8082. "
                 "Haas's own pages give the port (8082) but not the menu: unverified on John's control",
}
# What each link gives that the other does not, as read from the real agents (haas_mtc [V1][V2][U]) and
# the MDC queries this adapter sends (haas_proto). Said when only one answers, so nothing is lost silently.
ONLY_FROM = {
    "mtconnect": ("travel limits", "the maximum spindle speed", "the options list (rigid tapping, coolant and more)",
                  "alarm numbers and text", "the machine position while it moves", "probe and tool setter use in the tool table"),
    "mdc": ("spindle load, which OtterCNC uses to learn cutting force from your own jobs (no Haas agent publishes it)",),
}
MTC_OTHER_PORTS = (5000,)  # the MTConnect C++ agent's default Port (github.com/mtconnect/cppagent README), for an agent in front of the control


def _no_such_host(err: str) -> bool:
    """The name did not resolve (a typo such as "hello"): macOS, Linux and Windows wordings."""
    e = (err or "").lower()
    return any(k in e for k in ("nodename nor servname", "name or service not known", "getaddrinfo failed",
                                "no address associated", "temporary failure in name resolution"))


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
        return HP.parse(HP.unframe(self.ask_raw(q, var)))

    def ask_raw(self, q: int, var: int | None = None) -> bytes:
        """The reply line exactly as the control sent it (framing included)."""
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
        return raw

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            finally:
                self.sock = None


# ---------------------------------------------------------------- MTConnect parsing (haas_mtc)
parse_probe = M.parse_probe
parse_current = M.Current


STATE = {"ACTIVE": "Run", "INTERRUPTED": "Hold", "FEED_HOLD": "Hold", "STOPPED": "Idle", "READY": "Idle",
         "PROGRAM_STOPPED": "Idle", "PROGRAM_COMPLETED": "Idle", "OPTIONAL_STOP": "Hold", "WAIT": "Run", "BUSY": "Run", "IDLE": "Idle",
         "FEED HOLD": "Hold", "DOOR HOLD": "Hold", "SINGLE BLOCK STOP": "Hold", "ALARM ON": "Alarm"}


# ---------------------------------------------------------------- the reader
@dataclass(frozen=True)
class Found:
    mtconnect: bool
    mdc: bool
    mtc_error: str
    mdc_error: str
    mtc_port: int | None = None  # where MTConnect answered, when not on the port asked for

    def missing(self) -> dict:
        """{service: [what is lost without it]} for each service that does not answer while the other does."""
        if not self.ok:
            return {}
        return {k: list(ONLY_FROM[k]) for k, on in (("mtconnect", self.mtconnect), ("mdc", self.mdc)) if not on}

    @property
    def ok(self) -> bool:
        return self.mtconnect or self.mdc

    def message(self, host: str, known: bool = False) -> str:
        """What to do next, from how each service failed. known: a machine that answered before (it
        was added after a check), so silence means off or off the network, not a setting."""
        if self.mtconnect and self.mdc:
            return "MTConnect and MDC answer"
        if self.ok:
            missing = "mdc" if self.mtconnect else "mtconnect"
            lost = "; ".join(ONLY_FROM[missing])
            return (f"Only {'MTConnect' if self.mtconnect else 'MDC'} answers, so OtterCNC cannot read: {lost}. "
                    f"To read them, on the Haas {ENABLE_HELP[missing]}.")
        errs = (self.mtc_error, self.mdc_error)
        if any(_no_such_host(e) for e in errs):
            return f"{host} is not an address this computer can find. Type the IP shown on the Haas (Settings > Network)."
        unreachable = all(("timed out" in e or "No route" in e or "unreachable" in e) for e in errs)
        refused = all("refused" in e.lower() for e in errs)
        if known:
            if refused:
                return (f"The Haas at {host} is on the network but not sending data: it may still be starting up, "
                        "or MTConnect and Setting 143 were turned off. OtterCNC keeps trying.")
            return f"The Haas at {host} is not answering: it may be off or off the network. OtterCNC keeps trying."
        if unreachable:
            return (f"Nothing at {host}. Check the IP on the Haas (Settings > Network) "
                    "and that this computer is on the same network.")
        return (f"The Haas at {host} did not answer. On the Haas, {ENABLE_HELP['mdc']}, "
                f"and turn MTConnect on ({ENABLE_HELP['mtconnect']}).")

    def public(self, host: str) -> dict:
        return {"ok": self.ok, "mtconnect": self.mtconnect, "mdc": self.mdc, "message": self.message(host),
                "errors": {"mtconnect": self.mtc_error, "mdc": self.mdc_error}, "missing": self.missing(),
                "enable": {k: {"step": ENABLE_HELP[k], "source": ENABLE_SOURCE[k]} for k in self.missing()},
                "mtc_port": self.mtc_port}


class HaasReader:
    def __init__(self, host: str, mtc_port: int = HP.MTC_DEFAULT_PORT, mdc_port: int = HP.MDC_DEFAULT_PORT,
                 timeout: float = 3.0, gap_s: float = MDC_GAP_S) -> None:
        host = str(host).strip()
        if not host or any(c in host for c in "/ @?#"):
            raise HaasError(f"not an address: {host!r}")
        self.host, self.mtc_port, self.mdc_port, self.timeout, self.gap_s = host, int(mtc_port), int(mdc_port), timeout, gap_s
        self.mdc = _Mdc(host, self.mdc_port, timeout)
        self.found: Found | None = None
        self.known = False  # set by a watch on a machine already added: silence means offline
        self._units: str | None = None
        self.units_source = ""
        self.mtc_probe: M.Probe | None = None  # the agent's /probe, so /current reads the right device
        self.errors: dict[str, str] = {}  # the last read's failures per source (a failure on one link keeps the other's data)

    # ---- discovery: MTConnect first, then MDC
    def probe(self) -> Found:
        """Which links answer. MTConnect first: it is the primary source. When the agent does not answer
        on the port asked for, the C++ agent's default port is tried (GET /probe only), and kept if it answers."""
        mt_err = md_err = ""
        mt = md = False
        moved = None
        others = MTC_OTHER_PORTS if self.mtc_port == HP.MTC_DEFAULT_PORT else ()  # a port the person chose is kept
        for port in (self.mtc_port, *[p for p in others if p != self.mtc_port]):
            try:
                self.mtc_probe = parse_probe(_http_get(self.host, port, "/probe", self.timeout))
                mt = True
                if port != self.mtc_port:
                    moved, self.mtc_port = port, port
                break
            except (OSError, HaasError, ET.ParseError) as exc:
                mt_err = mt_err or (str(exc) or type(exc).__name__)
        if mt:
            mt_err = ""
        try:
            md = self.mdc.ask(100).ok
            if not md:
                md_err = "MDC answered but not Q100"
        except (OSError, HaasError) as exc:
            md_err = str(exc) or type(exc).__name__
        self.found = Found(mt, md, mt_err, md_err, moved)
        return self.found

    def _need(self) -> Found:
        f = self.found or self.probe()
        if not f.ok:
            raise HaasError(f.message(self.host, self.known))
        return f

    def _get(self, path: str) -> str:
        return _http_get(self.host, self.mtc_port, path, self.timeout)

    def _var(self, n: int) -> float | None:
        v = HP.parse_macro(self.mdc.ask(600, n))
        if self.gap_s:
            time.sleep(self.gap_s)
        return v

    # ---- reads
    def ask_raw(self, q: int, var: int | None = None) -> bytes:
        return self.mdc.ask_raw(q, var)

    def _current(self) -> M.Current:
        if self.mtc_probe is None:
            try:
                self.mtc_probe = parse_probe(self._get("/probe"))
            except (OSError, HaasError, ET.ParseError):
                pass
        return M.Current(self._get("/current"), self.mtc_probe)

    def _list(self, cur: M.Current, id_: str) -> list[float | None]:
        return M.floats(cur.text(id_, ids=(id_,), names=(id_,)))[0]

    # ---- reads
    def discover(self) -> dict:
        """Everything the control says about itself (haas_discover), with the raw replies."""
        self._need()
        return D.discover(self)

    def identity(self) -> dict:
        d = self.discover()
        ident = d["identity"]
        return {**ident, "options": d["options"], "source_services": [k for k, v in d["services"].items() if v],
                "formats": d["formats"]}

    def units(self) -> str:
        """The control's units, 'inch' or 'mm' (MDC variables are in them; MTConnect is always mm).
        In order: MDC against MTConnect on the same work offset (measured), MTConnect's Dimensioning
        (Setting 9), MDC's #20009 (Setting 9). Setting 9's coding (0 = inch) is UNVERIFIED in both."""
        if self._units:
            return self._units
        f = self._need()
        cur = None
        if f.mtconnect:
            try:
                cur = self._current()
            except (OSError, HaasError, ET.ParseError) as exc:
                self.errors["mtconnect"] = str(exc)
        if f.mdc and cur is not None:
            for g in HP.WORK_OFFSETS:
                mt = self._list(cur, g.lower())
                if mt and mt[0] and abs(mt[0]) > 1.0:
                    md = self._var(HP.work_offset_vars(g)[0])
                    if md:
                        self._units = "inch" if abs(md * MM_PER_INCH - mt[0]) < abs(md - mt[0]) else "mm"
                        self.units_source = f"MDC {g} X against MTConnect {g} X (measured)"
                        return self._units
        if cur is not None:
            u, how = M.control_units(cur)
            if u:
                self._units, self.units_source = u, f"MTConnect {how}"
                return self._units
        if f.mdc:
            s9 = self._var(HP.SETTING_BASE + HP.SETTING_UNITS)
            self._units = "inch" if s9 == 0 else "mm"
            self.units_source = f"MDC #{HP.SETTING_BASE + HP.SETTING_UNITS} = {s9} (Setting 9; 0 = inch, unverified)"
            return self._units
        self._units, self.units_source = "mm", "not published by the control: millimetres assumed"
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
        self.errors = {}
        cur = None
        if f.mtconnect:
            try:
                cur = self._current()
            except (OSError, HaasError, ET.ParseError) as exc:  # MDC below still reads (and vice versa)
                self.errors["mtconnect"] = str(exc) or type(exc).__name__
                if not f.mdc:
                    raise HaasError(f"MTConnect {self.host}:{self.mtc_port}: {exc}") from exc
        if cur is not None:
            pockets = self._list(cur, "pocket")
            rpm = M.floats(M.item(cur, "rpm"))[0]
            out.update(execution=M.item(cur, "execution"), program=M.item(cur, "program"), mode=M.item(cur, "mode"),
                       alarms=M.alarms(cur), rpm=rpm[0] if rpm else None, machine_mm=M.position(cur))
            parts = M.item(cur, "parts")
            try:
                out["parts"] = int(float(parts)) if parts else None
            except ValueError:
                out["parts"] = None
            if 0.0 in pockets:
                out["tool"] = pockets.index(0.0) + 1
            out["source"]["position"] = "mtconnect"
        if f.mdc:
            try:
                self._snapshot_mdc(out)
            except (OSError, HaasError) as exc:
                self.errors["mdc"] = str(exc) or type(exc).__name__
                if cur is None:
                    raise
        out["errors"] = dict(self.errors)
        exe = (out["execution"] or "").upper()
        out["state"] = "Alarm" if out["alarms"] else STATE.get(exe, "Idle")
        return out

    def _snapshot_mdc(self, out: dict) -> None:
        """The MDC part of a snapshot: load (#1098), and whatever MTConnect did not give."""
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

    def travel_mm(self) -> dict | None:
        f = self._need()
        if not f.mtconnect:
            return None
        got = M.limits(self._current())
        if got is None:
            return None
        hi, lo, _ = got
        out = {}
        for i, a in enumerate("xyz"):
            if i < len(hi) and i < len(lo) and hi[i] is not None and lo[i] is not None:
                out[a] = round(hi[i] - lo[i], 3)
        return out or None

    def max_rpm(self) -> float | None:
        if not self._need().mtconnect:
            return None
        v = M.floats(M.item(self._current(), "max_rpm"))[0]
        return v[0] if v and v[0] and v[0] > 0 else None

    def tool_table(self, count: int = 24) -> dict[int, dict]:
        """{tool: {length_mm, length_wear_mm, diameter_mm, diameter_wear_mm}} for tools with a length
        or a diameter. MTConnect lists when it answers (one request), else MDC #2001.. (4 per tool)."""
        f = self._need()
        rows: dict[int, dict] = {}
        if f.mtconnect:
            cur = self._current()
            cols = {k: self._list(cur, i) for k, i in (("length_mm", "lengthgeo"), ("length_wear_mm", "lengthwear"),
                                                       ("diameter_mm", "diamgeo"), ("diameter_wear_mm", "diamwear"))}
            n = max((len(v) for v in cols.values()), default=0)
            for t in range(1, n + 1):
                rows[t] = {k: (v[t - 1] if t - 1 < len(v) else None) for k, v in cols.items()}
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
            cur = self._current()
            for g in HP.WORK_OFFSETS:
                v = self._list(cur, g.lower())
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


def capture_with(reader: HaasReader, queries=None) -> dict:
    """Read-only recording of a control's replies, raw, through an open reader (haas_sim --capture
    replays it; haas_discover.interpret reads which formats matched)."""
    from controllers.haas_sim import CAPTURE_FORMAT
    f = reader.probe() if reader.found is None else reader.found
    raw = D.read_raw(reader, queries or CAPTURE_QUERIES, gap_s=reader.gap_s or MDC_GAP_S)
    out = {"format": CAPTURE_FORMAT, "taken": raw["taken"], "found": f.public(reader.host), "mdc": raw["mdc"],
           "mtconnect": raw["mtconnect"], "errors": raw["errors"]}
    return {**out, "formats": D.interpret(raw)["formats"]}


def capture(host: str, mtc_port: int = HP.MTC_DEFAULT_PORT, mdc_port: int = HP.MDC_DEFAULT_PORT) -> dict:
    """Read-only recording of a real control's replies, raw, for haas_sim --capture."""
    r = HaasReader(host, mtc_port, mdc_port)
    try:
        return capture_with(r)
    finally:
        r.close()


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
