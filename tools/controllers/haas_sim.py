"""A simulated Haas NGC mill (VF-2 class) on the network: an MTConnect agent and an MDC
(Setting 143) Q-command server over the same HaasMachine (haas_model.py), running a program
with a spindle load that answers the cut.

  uv run python -m controllers.haas_sim [--mtc-port 8082] [--mdc-port 5051] [--host 127.0.0.1]
                                        [--capture FILE] [--speed 1.0] [--mdc-style ngc|manual]
                                        [--variant NAME] [--page current-alarm] [--no-mtc] [--no-mdc]
                                        [--rotary HRT160] [--probe WIPS]
  or with Studio:  uv run python gserve.py --sim haas --port 8796 --no-record --no-mic

Formats: haas_proto.py (MDC) and the VF-4 capture [C] for MTConnect (item ids, components,
values). MTConnect 1.2, sender "NGC", device "dev1" / uuid "000", as captured. Note: the captured
agent publishes NO spindle load; neither does this one. Load is read over MDC (#1098).

Replay: --capture FILE serves a recording from a real control (haas.capture() writes one) for
every request it holds, byte for byte; anything not in it is simulated. That is how a format
marked ASSUMED gets checked against John's machine.

Real agents: --variant NAME serves the real /probe and /current of fixtures/haas_mtc/NAME (each
file names its source), as a static reply, and the MDC side answers with that machine's model,
serial and software: ngc-vf6-100.21.000.1101 (xyzact), ngc-vf6-100.21.000.1133 (per-axis items),
ngc-umc500ss-100.22.000.1014 (--page current-alarm: alarm 107), mtconnect-demo-2.8 (several
devices, UNAVAILABLE). --no-mtc / --no-mdc leave a link off, as a control with MTConnect off or
Setting 143 = 0; HaasSim.set_services() turns one on or off while it runs.

Binds 127.0.0.1 unless told otherwise. Never 8765.
"""
from __future__ import annotations

import datetime as dt
import json
import socket
import socketserver
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape

from controllers import haas_proto as HP
from controllers.haas_model import WORK_OFFSETS, HaasMachine, MachineSpec

FORBIDDEN_PORTS = (8765,)
# Options the simulated control lists under ControlOptionsFeatures. The ids and names are the
# simulator's own guesses (the VF-4 capture [C] shows only MaxPurchSpindleSpeed there); Studio
# lists whatever a real control publishes in that component, so nothing depends on these names.
SIM_OPTIONS = (("optrigidtap", "RigidTapping", "ON"), ("opttsc", "ThroughSpindleCoolant", "OFF"),
               ("opthsm", "HighSpeedMachining", "ON"), ("optmacros", "Macros", "ON"),
               ("opttcpockets", "ToolChangerPockets", "20"))


def sim_options(m: HaasMachine) -> tuple:
    """SIM_OPTIONS with this machine's pockets, and its rotary and probe options when fitted."""
    s = m.spec
    out = [(i, n, str(s.tool_pockets) if i == "opttcpockets" else v) for i, n, v in SIM_OPTIONS]
    out.append(("opt4thaxis", "FourthAxis", "ON" if s.rotary else "OFF"))
    out.append(("optwips", "WIPS", "ON" if s.probe else "OFF"))
    return tuple(out)
CAPTURE_FORMAT = "otter-haas-capture/1"
VARIANTS = Path(__file__).parent / "fixtures" / "haas_mtc"


def variants() -> list[str]:
    return sorted(d.name for d in VARIANTS.iterdir() if (d / "probe.xml").is_file() and (d / "current.xml").is_file())


def variant_pages(name: str, page: str = "current") -> dict[str, str]:
    """{'/probe': xml, '/current': xml} of a real agent's replies (fixtures/haas_mtc/<name>)."""
    if name not in variants():
        raise ValueError(f"no MTConnect variant {name!r}: one of {', '.join(variants())}")
    d = VARIANTS / name
    cur = d / f"{page}.xml"
    if not cur.is_file():
        raise ValueError(f"variant {name} has no page {page!r}")
    return {"/probe": (d / "probe.xml").read_text(), "/current": cur.read_text()}


def variant_spec(name: str, base: MachineSpec | None = None) -> MachineSpec:
    """The MDC side's identity from the variant's own /probe, so both links describe one machine."""
    from dataclasses import replace
    from controllers import haas_mtc as M
    p = M.parse_probe(variant_pages(name)["/probe"])
    b = base or MachineSpec()
    return replace(b, model=p.model or b.model, serial=p.serial or b.serial, software=p.software or b.software)


# ---------------------------------------------------------------- the demo program
FIXTURES = Path(__file__).parent / "haas_sim_program"


def demo_program() -> tuple[str, list[dict]]:
    """What the simulated VF-2 runs in a loop (haas_sim_program/O01234.nc + .cut.json): a 1/2 in end
    mill taking six side cuts 10 mm deep, 40 % of its diameter wide, in 6061 at 1500 mm/min, then
    a G83 drill pattern. Written once by our own Haas post (cam.posts.haas); the cut map says how
    deep and how wide each cutting move is, as the post's sidecar would."""
    text = (FIXTURES / "O01234.nc").read_text()
    cuts = json.loads((FIXTURES / "O01234.cut.json").read_text())["cuts"]
    return text, cuts


# ---------------------------------------------------------------- MTConnect XML
def _ts() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _list(vals, fmt: str = "{:.4f}") -> str:
    return ",".join(fmt.format(v) for v in vals)


def probe_xml(m: HaasMachine) -> str:
    """The device model: the subset of the captured VF-4 probe that Studio reads, same ids [C]."""
    s = m.spec
    items = {
        "Controller cont1 MachineController": [("mcond", "CONDITION", "SYSTEM", "MachineCondition"),
                                               ("aalarms", "EVENT", "MESSAGE", "ActiveAlarms"),
                                               ("mode", "EVENT", "CONTROLLER_MODE", "Mode"),
                                               ("rstat", "EVENT", "EXECUTION", "RunStatus"),
                                               ("ncprog", "EVENT", "PROGRAM", "Program"),
                                               ("m30c1", "EVENT", "MESSAGE", "M30Counter1"),
                                               ("estop", "EVENT", "EMERGENCY_STOP", "EmergencyStop"),
                                               ("sspeed", "SAMPLE", "SPINDLE_SPEED", "SpindleSpeed"),
                                               ("tcycle", "SAMPLE", "ACCUMULATED_TIME", "ThisCycle"),
                                               ("lcycle", "SAMPLE", "ACCUMULATED_TIME", "LastCycle")],
        "Spindles spindles Spindles": [("sp1maxpwr", "EVENT", "MESSAGE", "SpindleMaxPower")],
        "Pathposition pathposition PathPosition": [("xyzact", "SAMPLE", "PATH_POSITION", "XYZActual")],
        "Linearrotary linearrotary LinearRotary": [("linearposlimit", "EVENT", "MESSAGE", "LinearPositiveLimit"),
                                                   ("linearneglimit", "EVENT", "MESSAGE", "LinearNegativeLimit")],
        "Gcodeoffset gcodeoffset GCodeOffset": [(g.lower(), "EVENT", "WORK_OFFSET", g) for g in WORK_OFFSETS],
        "Lengthandwear lengthandwearmill LengthAndWearMill": [(i, "EVENT", "MESSAGE", n) for i, n in (
            ("lengthgeo", "LengthGeometry"), ("lengthwear", "LengthWear"), ("diamgeo", "DiameterGeometry"),
            ("diamwear", "DiameterWear"), ("pocket", "Pocket"))],
        "Controloptionsfeatures cof ControlOptionsFeatures": [("maxpurchspindlesp", "EVENT", "MESSAGE", "MaxPurchSpindleSpeed"),
                                                              *[(i, "EVENT", "MESSAGE", n) for i, n, _ in sim_options(m)]],
    }
    comps = []
    for head, its in items.items():
        comp, cid, name = head.split()
        di = "".join(f'<DataItem id="{i}" category="{c}" type="{t}" name="{n}"/>' for i, c, t, n in its)
        comps.append(f'<{comp} id="{cid}" name="{name}"><DataItems>{di}</DataItems></{comp}>')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<MTConnectDevices xmlns="urn:mtconnect.org:MTConnectDevices:1.2">'
            f'<Header creationTime="{_ts()}" sender="NGC" instanceId="1" version="1.2.0.1.2" bufferSize="333"/>'
            '<Devices><Device id="dev1" name="Machine" uuid="000" sampleInterval="1000">'
            f'<Description manufacturer="Haas" model="{escape(s.model)}" serialNumber="{escape(s.serial)}" '
            f'softwareVersion="REL-{escape(s.software)}" machineType="MILL"/>'
            '<DataItems><DataItem id="avail" category="EVENT" type="AVAILABILITY" name="Availability"/></DataItems>'
            f'<Components>{"".join(comps)}</Components></Device></Devices></MTConnectDevices>\n')


class _Seq:
    def __init__(self) -> None:
        self.n = 0
        self._lock = threading.Lock()

    def next(self) -> int:
        with self._lock:
            self.n += 1
            return self.n


def current_xml(m: HaasMachine, seq: _Seq) -> str:
    st = m.state()
    ts = _ts()

    def ev(tag: str, i: str, name: str, val: str, extra: str = "") -> str:
        return f'<{tag} dataItemId="{i}" timestamp="{ts}" sequence="{seq.next()}" name="{name}"{extra}>{val}</{tag}>'
    exe = {"READY": "STOPPED", "PROGRAM_COMPLETED": "STOPPED"}.get(st["execution"], st["execution"])  # idle = STOPPED [L]
    if st["alarms"]:
        al = "".join(f'<Alarm alarmNumber="{a["code"]}" timestamp="{ts}">{a["code"]}     {escape(a["text"])}</Alarm>'
                     for a in st["alarms"])
        alarms = f"<Haas><Alarms>{al}</Alarms></Haas>"
        cond = f'<Fault dataItemId="mcond" timestamp="{ts}" sequence="{seq.next()}" type="SYSTEM" name="MachineCondition"/>'
    else:
        alarms = "NO ACTIVE ALARMS"
        cond = f'<Normal dataItemId="mcond" timestamp="{ts}" sequence="{seq.next()}" type="SYSTEM" name="MachineCondition"/>'
    tools = m.tool_table()
    n_t = max(30, max(tools) if tools else 0)
    lg = [tools.get(i, {}).get("length_mm", 0.0) for i in range(1, n_t + 1)]
    lw = [tools.get(i, {}).get("length_wear_mm", 0.0) for i in range(1, n_t + 1)]
    dg = [tools.get(i, {}).get("diameter_mm", 0.0) for i in range(1, n_t + 1)]
    dw = [tools.get(i, {}).get("diameter_wear_mm", 0.0) for i in range(1, n_t + 1)]
    # Pocket: tool number per pocket, 0 = the pocket whose tool is in the spindle, -101 empty [C]
    pockets = [(0 if i == st["tool"] else i) if i <= m.spec.tool_pockets else -101 for i in range(1, n_t + 1)]
    mtc_mode = {"MEM": "AUTOMATIC", "MDI": "MANUAL_DATA_INPUT", "JOG": "MANUAL", "ZERO RET": "MANUAL"}.get(st["mode"], "EDIT")
    s = m.spec
    neg = [-v for v in s.travel_mm]
    offs = m.work_offsets()
    prog = st["program_name"] or st["program"]
    ctl = "".join([
        ev("ControllerMode", "mode", "Mode", mtc_mode),
        ev("Execution", "rstat", "RunStatus", exe), ev("Program", "ncprog", "Program", escape(prog)),
        ev("Message", "m30c1", "M30Counter1", str(st["parts"])), ev("Message", "aalarms", "ActiveAlarms", alarms),
        ev("EmergencyStop", "estop", "EmergencyStop", "TRIGGERED" if st.get("estop") else "ARMED"),
        ev("AccumulatedTime", "lcycle", "LastCycle", f"{m.last_cycle_s:.0f}")])
    samples = ev("SpindleSpeed", "sspeed", "SpindleSpeed", f"{st['rpm']:.6f}", ' subType="ACTUAL"')
    streams = [
        ("Controller", "cont1", "MachineController", f"<Samples>{samples}</Samples><Events>{ctl}</Events><Condition>{cond}</Condition>"),
        ("Spindles", "spindles", "Spindles", f"<Events>{ev('Message', 'sp1maxpwr', 'SpindleMaxPower', f'{s.rated_power_w / 1000:.1f}')}</Events>"),
        ("Pathposition", "pathposition", "PathPosition",
         f"<Samples>{ev('PathPosition', 'xyzact', 'XYZActual', _list(st.get('actual', st['machine'])), ' subType=\"ACTUAL\"')}</Samples>"),
        ("Linearrotary", "linearrotary", "LinearRotary",
         "<Events>" + ev("Message", "linearposlimit", "LinearPositiveLimit", "0.0,0.0,0.0,N/A,N/A,N/A")
         + ev("Message", "linearneglimit", "LinearNegativeLimit", _list(neg, "{:.1f}") + ",N/A,N/A,N/A") + "</Events>"),
        ("Gcodeoffset", "gcodeoffset", "GCodeOffset",
         "<Events>" + "".join(ev("WorkOffset", g.lower(), g, _list((*offs[g], 0.0))) for g in WORK_OFFSETS) + "</Events>"),
        ("Lengthandwear", "lengthandwearmill", "LengthAndWearMill", "<Events>" + "".join([
            ev("Message", "lengthgeo", "LengthGeometry", _list(lg)), ev("Message", "lengthwear", "LengthWear", _list(lw)),
            ev("Message", "diamgeo", "DiameterGeometry", _list(dg)), ev("Message", "diamwear", "DiameterWear", _list(dw)),
            ev("Message", "pocket", "Pocket", ",".join(str(p) for p in pockets))]) + "</Events>"),
        ("Controloptionsfeatures", "cof", "ControlOptionsFeatures",
         f"<Events>{ev('Message', 'maxpurchspindlesp', 'MaxPurchSpindleSpeed', f'{s.max_rpm:.0f}')}"
         + "".join(ev("Message", i, n, v) for i, n, v in sim_options(m)) + "</Events>"),
    ]
    body = "".join(f'<ComponentStream component="{c}" componentId="{i}" name="{n}">{x}</ComponentStream>' for c, i, n, x in streams)
    avail = f'<ComponentStream component="Device" componentId="dev1" name="Machine"><Events>{ev("Availability", "avail", "Availability", "AVAILABLE")}</Events></ComponentStream>'
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<MTConnectStreams xmlns="urn:mtconnect.org:MTConnectStreams:1.2">'
            f'<Header creationTime="{ts}" sender="NGC" instanceId="1" version="1.2.0.1.2" bufferSize="333" '
            f'firstSequence="1" lastSequence="{seq.n}" nextSequence="{seq.n + 1}"/>'
            f'<Streams><DeviceStream name="Machine" uuid="000">{avail}{body}</DeviceStream></Streams></MTConnectStreams>\n')


# ---------------------------------------------------------------- MDC replies
def mdc_reply(m: HaasMachine, line: str, style: str = "ngc") -> str:
    """One query line (without CR LF) -> reply payload. Formats per haas_proto and the manual's
    Table T9.1 [OM]: Q100-Q104 identity and mode, Q200 tool changes, Q201 tool in use, Q300/Q301
    power-on and motion time, Q303/Q304 last and previous cycle, Q402/Q403 the M30 counters, Q500
    three-in-one, Q600 any macro or system variable; E writes a variable (bare 'E' as the manual
    writes it, or '?E')."""
    s = line.strip()
    body = s[1:] if s.startswith("?") else s
    if body.startswith("E") and body[1:2].isdigit():  # a write: the control sets the variable and answers '!' [M]
        try:
            var, val = body[1:].split()
            m.write_var(int(var), float(val))
            return "!"
        except (ValueError, KeyError):
            return "?"
    if not s.startswith("?"):
        return f"?, {s}"
    st = m.state()
    if body == "Q100":
        return f"SERIAL NUMBER, {m.spec.serial}"
    if body == "Q101":
        return f"SOFTWARE, VER {m.spec.software}"
    if body == "Q102":
        return f"MODEL, {m.spec.model.replace('-', '')}D"  # the manual's 'VF2D'
    if body == "Q104":
        return f"MODE, ({st['mode']})" if style == "manual" else f"MODE, {st['mode']}"
    if body == "Q201":
        return f"USING TOOL, {st['tool']}"
    if body in ("Q200", "Q300", "Q301", "Q303", "Q304", "Q403"):
        c = m.counters(st)
        busy = st["execution"] == "ACTIVE"
        return {"Q200": f"TOOL CHANGES, {c['tool_changes']}", "Q300": f"P.O. TIME, {c['power_on']}",
                "Q301": f"C.S. TIME, {c['motion']}", "Q303": f"LAST CYCLE, {c['last_cycle']}",
                "Q304": f"PREV CYCLE, {c['prev_cycle']}",
                # the manual's example: '>Q403 M30 #2, 553 STATUS, BUSY (if in cycle)'
                "Q403": f"M30 #2, {c['parts2']}" + (" STATUS, BUSY" if busy else "")}[body]
    if body == "Q402":
        return f"M30 #1, {st['parts']}"
    if body == "Q500":
        if st["execution"] == "ACTIVE":
            return "STATUS, BUSY"
        word = "ALARM ON" if st["alarms"] else "IDLE"
        return f"PROGRAM, {st['program']}, {word}, PARTS, {st['parts']}"
    if body.startswith("Q600"):
        try:
            var = int(body[4:].strip())
        except ValueError:
            return f"?, {s}"
        return HP.fmt_macro(var, m.read_var(var, st), style)
    return f"?, {s}"


# ---------------------------------------------------------------- servers
class _MdcHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        sim: HaasSim = self.server.sim  # type: ignore[attr-defined]
        if not sim._join(self):
            self.wfile.write(HP.frame("?, TOO MANY CONNECTIONS"))  # ASSUMED: what a 3rd client sees
            return
        try:
            while True:
                raw = self.rfile.readline(512)
                if not raw:
                    return
                sim.received.append(raw)
                line = raw.decode("ascii", "replace").strip()
                if not line:
                    continue
                key = line
                rec = sim.capture.get("mdc", {}).get(key)
                out = rec.encode("latin-1") if rec is not None else HP.frame(mdc_reply(sim.machine, line, sim.mdc_style),
                                                                              classic=sim.classic)
                sim._broadcast(out)  # "Output requested by one connection is sent to all" [M]
        finally:
            sim._leave(self)


class _TCP(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _mtc_handler(sim: "HaasSim"):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a) -> None:  # quiet
            pass

        def do_GET(self) -> None:
            sim.http_log.append(("GET", self.path))
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            rec = sim.capture.get("mtconnect", {}).get(path)
            if rec is None and sim.pages:
                rec = sim.pages.get("/current" if path in ("/sample", "/") else path)
            if rec is not None:
                body = rec
            elif path == "/probe":
                body = probe_xml(sim.machine)
            elif path in ("/current", "/sample", "/"):
                body = current_xml(sim.machine, sim.seq)
            else:
                self.send_error(404)
                return
            b = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/xml")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_POST(self) -> None:  # the agent is read-only
            sim.http_log.append((self.command, self.path))
            self.send_error(405)

        do_PUT = do_DELETE = do_POST
    return H


class HaasSim:
    """Both servers over one machine. port 0 = any free port (tests); .mtc_port / .mdc_port
    give the bound ones. mtc/mdc False leaves that service off, as a control with Setting 143
    = 0 or MTConnect off would."""

    def __init__(self, machine: HaasMachine | None = None, *, host: str = "127.0.0.1",
                 mtc_port: int = HP.MTC_DEFAULT_PORT, mdc_port: int = HP.MDC_DEFAULT_PORT, mtc: bool = True,
                 mdc: bool = True, capture: dict | None = None, mdc_style: str = "ngc", classic: bool = False,
                 program: tuple[str, list] | None = None, max_clients: int = 2, variant: str | None = None,
                 page: str = "current") -> None:
        for p in (mtc_port, mdc_port):
            if p in FORBIDDEN_PORTS:
                raise ValueError(f"port {p} is the live app's; pick another")
        if capture and capture.get("format") != CAPTURE_FORMAT:
            raise ValueError(f"not a Haas capture (format {capture.get('format')!r})")
        self.pages = variant_pages(variant, page) if variant else {}
        self.variant = variant
        self.machine = machine or (HaasMachine(variant_spec(variant)) if variant else HaasMachine())
        self.capture = capture or {}
        self.mdc_style, self.classic, self.max_clients = mdc_style, classic, max_clients
        self.seq = _Seq()
        self.received: list[bytes] = []  # every MDC line any client sent
        self.http_log: list[tuple[str, str]] = []  # every MTConnect request (method, path)
        self._clients: list = []
        self._clock = threading.Lock()
        text, cuts = program or demo_program()
        self.machine.load(text, cuts, name="O01234 SIM SIDE CUTS")
        self.machine.cycle_start()
        self._mtc = self._mdc = None
        self._threads: list[threading.Thread] = []
        self.host = host
        self._ports = {"mtc": mtc_port, "mdc": mdc_port}
        if mtc:
            self._start("mtc")
        if mdc:
            self._start("mdc")
        else:
            self.machine.settings[143] = 0

    def _start(self, which: str) -> None:
        port = self._ports[which]
        if which == "mtc":
            srv = self._mtc = ThreadingHTTPServer((self.host, port), _mtc_handler(self))
        else:
            srv = self._mdc = _TCP((self.host, port), _MdcHandler)
            srv.sim = self  # type: ignore[attr-defined]
        self._ports[which] = srv.server_address[1]  # port 0 -> the one bound, kept for a restart
        if which == "mdc":
            self.machine.settings[143] = self._ports["mdc"]  # Setting 143 is the MDC port [OM]
        self._spawn(lambda: srv.serve_forever(poll_interval=0.05))

    def set_services(self, mtc: bool | None = None, mdc: bool | None = None) -> None:
        """Turn MTConnect or MDC on or off while running, on the same ports: what a machinist does at
        the control (MTConnect on, Setting 143), for the guide's Check again."""
        for which, want in (("mtc", mtc), ("mdc", mdc)):
            if want is None:
                continue
            srv = self._mtc if which == "mtc" else self._mdc
            if want and srv is None:
                self._start(which)
            elif not want and srv is not None:
                srv.shutdown()
                srv.server_close()
                if which == "mtc":
                    self._mtc = None
                else:
                    self._mdc = None
                    self.machine.settings[143] = 0  # 0 = MDC off [OM Setting 143]

    def _spawn(self, fn) -> None:
        t = threading.Thread(target=fn, daemon=True)
        t.start()
        self._threads.append(t)

    @property
    def mtc_port(self) -> int | None:
        return self._mtc.server_address[1] if self._mtc else None

    @property
    def mdc_port(self) -> int | None:
        return self._mdc.server_address[1] if self._mdc else None

    def _join(self, h) -> bool:
        with self._clock:
            if len(self._clients) >= self.max_clients:
                return False
            self._clients.append(h)
            return True

    def _leave(self, h) -> None:
        with self._clock:
            if h in self._clients:
                self._clients.remove(h)

    def _broadcast(self, data: bytes) -> None:
        with self._clock:
            cs = list(self._clients)
        for c in cs:
            try:
                c.wfile.write(data)
                c.wfile.flush()
            except OSError:
                pass

    def close(self) -> None:
        for srv in (self._mtc, self._mdc):
            if srv is not None:
                srv.shutdown()
                srv.server_close()
        self._mtc = self._mdc = None


def load_capture(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text())
    if data.get("format") != CAPTURE_FORMAT:
        raise ValueError(f"{path}: not a Haas capture ({CAPTURE_FORMAT})")
    return data


def _opt(argv: list[str], name: str, default: str | None = None) -> str | None:
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def spec_from_sim(sp) -> MachineSpec:
    """The simulated control's MachineSpec from a machine's SimSpec (simmachine.spec.spec_for): its
    name, travel, spindle, rapids, max cutting feed and tool changer (kind, pockets, tool-to-tool and
    chip-to-chip times), so `gserve --sim haas-mini-mill` answers as a Mini Mill and not as the VF-2
    whose numbers MachineSpec defaults to. A value the preset does not give keeps MachineSpec's."""
    from dataclasses import replace
    b = MachineSpec()
    kw: dict = {}
    name = str(getattr(sp, "name", "") or "")
    if name:
        kw["model"] = name[5:] if name.lower().startswith("haas ") else name
    tr = getattr(sp, "travel", None) or {}
    if all(a in tr for a in "XYZ"):
        kw["travel_mm"] = tuple(float(tr[a]) for a in "XYZ")
    spin = getattr(sp, "spindle", None) or {}
    rpm = spin.get("rpm")
    if isinstance(rpm, (list, tuple)) and rpm and rpm[-1]:
        kw["max_rpm"] = float(rpm[-1])
    if spin.get("power_w"):
        kw["rated_power_w"] = float(spin["power_w"])
    rates = [float(a["max_rate_mm_min"]) for a in (getattr(sp, "axes", None) or {}).values() if a.get("max_rate_mm_min")]
    if rates:
        kw["rapid_mm_min"] = min(rates)
    cut = (getattr(sp, "errors", None) or {}).get("max_cut_mm_min")
    if isinstance(cut, dict) and cut.get("value"):
        kw["max_cut_mm_min"] = float(cut["value"])
    tc = getattr(sp, "tool_changer", None)
    if isinstance(tc, dict) and tc.get("kind") == "manual":
        # no tool changer (a Haas TM-1 / TM-2): M06 is the operator's change, not timed by any source
        kw.update(changer="manual", tool_pockets=0, tool_to_tool_s=0.0, chip_to_chip_s=0.0)
    elif isinstance(tc, dict):
        if tc.get("pockets"):
            kw["tool_pockets"] = int(tc["pockets"])
        if tc.get("change_s"):
            kw["tool_to_tool_s"] = float(tc["change_s"])
        if tc.get("chip_to_chip_s"):
            kw["chip_to_chip_s"] = float(tc["chip_to_chip_s"])
        if tc.get("kind"):
            kw["changer"] = str(tc["kind"])
    return replace(b, **kw)


def from_argv(argv: list[str], prefix: str = "--", base: MachineSpec | None = None) -> HaasSim:
    """The simulator from command-line options; base: the machine's own spec (spec_from_sim), else
    MachineSpec's VF-2 defaults."""
    cap = _opt(argv, f"{prefix}capture")
    var = _opt(argv, f"{prefix}variant")
    spec = variant_spec(var, base) if var else (base or MachineSpec())
    from dataclasses import replace
    spec = replace(spec, rotary=_opt(argv, f"{prefix}rotary"), probe=_opt(argv, f"{prefix}probe"))
    return HaasSim(HaasMachine(spec, speed=float(_opt(argv, f"{prefix}speed", "1.0"))),
                   variant=var, page=_opt(argv, f"{prefix}page", "current"),
                   mtc=f"{prefix}no-mtc" not in argv, mdc=f"{prefix}no-mdc" not in argv,
                   host=_opt(argv, f"{prefix}host", "127.0.0.1"),
                   mtc_port=int(_opt(argv, f"{prefix}mtc-port", str(HP.MTC_DEFAULT_PORT))),
                   mdc_port=int(_opt(argv, f"{prefix}mdc-port", str(HP.MDC_DEFAULT_PORT))),
                   capture=load_capture(cap) if cap else None, mdc_style=_opt(argv, f"{prefix}mdc-style", "ngc"))


def main(argv: list[str]) -> None:
    sim = from_argv(argv)
    mt = f"http://127.0.0.1:{sim.mtc_port}/current" if sim.mtc_port else "off"
    md = f"127.0.0.1:{sim.mdc_port}" if sim.mdc_port else "off"
    print(f"Simulated Haas {sim.machine.spec.model}{f' ({sim.variant}, real agent replies)' if sim.variant else ''}: "
          f"MTConnect {mt}, MDC {md}", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        sim.close()


if __name__ == "__main__":
    main(sys.argv[1:])
