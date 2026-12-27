"""The simulated Haas VF-2's state: identity, tool table, work offsets, the umbrella tool changer,
an optional A axis (rotary table), modes, alarms, timers and counters, a program running on a
clock, and a spindle load that answers the cut. haas_sim.py serves it over MTConnect and MDC;
nothing here knows a wire format.

The machine runs one Haas program (our post's dialect: G00/G01, G81/G83/G73 with G98/G99, G43,
G54-G59, T M06, S M03/M05, M07/M08/M09, G28 G91 Z0, M30, and A words when a rotary is fitted) in a
loop, as an operator pressing Cycle Start again would, counting parts. Spindle load:

    load % = 100 * (idle(rpm) + Kc * MRR) / rated power,   MRR = ap * ae * D * feed / 60

with ap/ae/D from the program's cut map (the same sidecar the post writes) and Kc per material
the simulator's hidden truth, so passive learning can be checked against a known answer.

Coordinates: Haas machine coordinates are 0 at home and negative into the travel. A tool tip at
work position W sits at machine W + work offset (+ tool length on Z).

Sources (docs/machines/haas-vf-2/SOURCES.md lists them with links and dates):
  [OM]  Haas Mill NGC Operator's Manual 2020: 6.13.7 macro variable table, 9.2.11 MDC
        (T9.1 queries, E command ranges), Setting 143, M06, 4.13 tool changers, T2.17 modes.
  [SM]  Haas VF-Series Service Manual 96-8100 rev C, June 2001: alarm list (101-...), backlash
        acceptance, Parameter 13 backlash compensation.
  [UK]  haas.co.uk VF-2 page: tool changer 20 pockets, tool-to-tool 4.2 s, chip-to-chip 4.5 s,
        rapids, thrust; HRT160 page: 130 deg/s, 30 arc-sec backlash, +-15 accuracy, 10 repeat.
  [MLD] Haas VF-2/VF-2SS/VF-2TR Machine Layout Drawing 1/17/2023, p. 6: 20-pocket umbrella on a
        23 in (585 mm) tool circle, 9 in (230 mm) umbrella travel.
Anything marked ASSUMED is the simulator's choice where no public source says.
"""
from __future__ import annotations

import math
import random
import re
import threading
import time
from dataclasses import dataclass, field, replace

MM_PER_INCH = 25.4
WORK_OFFSETS = ("G54", "G55", "G56", "G57", "G58", "G59")
MODES = ("MEM", "MDI", "JOG", "ZERO RET", "EDIT", "LIST PROG")  # [OM T2.17]; Q104 says "(MEM)" [OM T9.1]

# Alarm texts. Numbers and titles from Haas's own alarm list [SM]; 107 in the NGC wording a real
# NGC agent publishes (fixtures/haas_mtc/ngc-umc500ss-100.22.000.1014: "107 EMERGENCY STOP").
ALARMS = {
    102: "SERVOS OFF", 103: "X SERVO ERROR TOO LARGE", 104: "Y SERVO ERROR TOO LARGE",
    105: "Z SERVO ERROR TOO LARGE", 106: "A SERVO ERROR TOO LARGE", 107: "EMERGENCY STOP",
    108: "X SERVO OVERLOAD", 109: "Y SERVO OVERLOAD", 110: "Z SERVO OVERLOAD", 111: "A SERVO OVERLOAD",
    115: "TURRET ROTATE FAULT", 116: "SPINDLE ORIENTATION FAULT", 120: "LOW AIR PRESSURE",
    121: "LOW LUBE OR LOW PRESSURE", 127: "NO TURRET MARK", 130: "TOOL UNCLAMPED", 131: "TOOL NOT CLAMPED",
    145: "X LIMIT SWITCH", 146: "Y LIMIT SWITCH", 147: "Z LIMIT SWITCH", 149: "SPINDLE TURNING",
    150: "Z AND TOOL INTERLOCKED", 253: "ELECTRONICS OVERHEAT", 316: "X OVER TRAVEL RANGE",
    317: "Y OVER TRAVEL RANGE", 318: "Z OVER TRAVEL RANGE", 320: "NO FEED RATE SPECIFIED",
    328: "INVALID TOOL NUMBER", 332: "H AND T NOT MATCHED", 336: "A-AXIS DISABLED", 390: "NO SPINDLE SPEED",
}

# Umbrella changer sequence inside the published tool-to-tool time. The total is Haas's [UK]; the
# split between the steps is ASSUMED (no public source times each step).
CHANGER_PHASES = (("slide_in", 0.15), ("release", 0.15), ("index", 0.40), ("clamp", 0.15), ("slide_out", 0.15))


@dataclass(frozen=True)
class MachineSpec:
    """VF-2 values from Haas's published specifications (haas.co.uk VF-2 page, read 2026-12-21
    and 2026-12-26; the MLD of 1/17/2023). rotary/probe are options the machine may not have."""
    model: str = "VF-2"
    travel_mm: tuple[float, float, float] = (762.0, 406.0, 508.0)  # 30 x 16 x 20 in [UK]
    max_rpm: float = 8100.0
    rated_power_w: float = 22400.0  # 30 hp peak
    rapid_mm_min: float = 25400.0  # 1000 ipm
    max_cut_mm_min: float = 16510.0  # 650 ipm
    tool_pockets: int = 20  # carousel, 20 pockets [UK]
    changer: str = "umbrella"  # umbrella | side_mount | manual: the kind the changer reports (sim.tool_changer.kind);
    # manual: no tool changer (Haas TM-1 / TM-2), the operator changes the tool at M06, no pocket limit
    tool_to_tool_s: float = 4.2  # [UK] Tool-to-Tool (avg)
    chip_to_chip_s: float = 4.5  # [UK] Chip-to-Chip (avg)
    serial: str = "1234567"  # a simulator's serial, never a real machine's
    software: str = "100.24.000.1012"  # assumed shape of an NGC version string
    true_kc_n_mm2: tuple = (("6061", 750.0), ("1018", 2000.0), ("304", 2400.0))
    rotary: str | None = None  # "HRT160" when the A axis option is fitted
    rotary_max_dps: float = 130.0  # HRT160 max speed 0.001 to 130 deg/s [UK]
    rotary_backlash_arcsec: float = 30.0  # HRT160 [UK]
    probe: str | None = None  # "WIPS" when the probing option is fitted
    # lost motion seen at a reversal, per axis (um). 0 = a perfectly compensated axis. The preset's
    # sim block carries the cited acceptance limit (5.08 um, [SM]); the simulator uses what it is given.
    lost_motion_um: tuple[float, float, float] = (0.0, 0.0, 0.0)


@dataclass(frozen=True)
class Motion:
    a: tuple[float, float, float]  # work mm
    b: tuple[float, float, float]
    feed: float  # mm/min
    rapid: bool
    line: int
    tool: int
    rpm: float
    offset: str
    cut: dict | None = None  # ap_mm, ae_frac, diameter_mm, material
    aa: float = 0.0  # A axis, degrees, start and end
    ab: float = 0.0
    za_machine: float | None = None  # start Z given in machine coordinates (after a tool change)
    zb_machine: float | None = None  # end Z given in machine coordinates (to the tool change position)
    tc: tuple[int, int] | None = None  # a tool change (from tool, to tool); a == b
    dwell_s: float = 0.0


class ProgramError(ValueError):
    pass


_WORD = re.compile(r"([A-Z])\s*([-+]?\d*\.?\d+)")


def read_program(text: str, cut_map: list[dict] | None = None, *, pockets: int | None = 20,
                 rotary: bool = False) -> tuple[int, list[Motion]]:
    """Our post's dialect -> (O-number, motions). Anything else is refused: the simulator runs
    what we write, and a real control would alarm on the same mistakes. pockets None: no tool
    changer (a toolroom mill's manual changes), so no pocket count limits T."""
    onum, motions = 0, []
    pos = [0.0, 0.0, 25.0]
    apos = 0.0
    k = 1.0
    mode, retract, tool, rpm, offset, feed = "G00", "G98", 0, 0.0, "G54", 0.0
    spindle = False
    after_tc = False
    cyc: dict | None = None
    for n, raw in enumerate(text.splitlines(), 1):
        s = re.sub(r"\(.*?\)", "", raw).strip().upper()
        if not s or s == "%":
            continue
        if s.startswith("O") and onum == 0:
            onum = int(s[1:].split()[0])
            continue
        w = _WORD.findall(s)
        gs = [float(v) for a, v in w if a == "G"]
        ms = [int(float(v)) for a, v in w if a == "M"]
        vals = {a: float(v) for a, v in w if a not in "GM"}
        if 91 in gs and 28 in gs:
            continue  # Z home: the next tool starts from clearance
        if 20 in gs:
            k = MM_PER_INCH
        if 21 in gs:
            k = 1.0
        for g in gs:
            if g in (0, 1):
                mode, cyc = f"G0{int(g)}", None
            elif g in (81, 83, 73):
                mode, cyc = f"G{int(g)}", {}
            elif g == 80:
                mode, cyc = "G80", None
            elif g in (98, 99):
                retract = f"G{int(g)}"
            elif 54 <= g <= 59:
                offset = f"G{int(g)}"
        if "T" in vals and 6 in ms:
            new = int(vals["T"])
            if new < 1 or (pockets is not None and new > pockets):
                raise ProgramError(f"line {n}: alarm 328 {ALARMS[328]}: T{new} on a {pockets}-pocket changer")
            if new != tool:  # ASSUMED: M06 with the tool already in the spindle changes nothing
                # M06 stops the spindle and coolant, moves Z to the tool change position, orients [OM M06]
                motions.append(Motion(tuple(pos), tuple(pos), 0.0, True, n, tool, 0.0, offset, zb_machine=0.0))
                motions.append(Motion(tuple(pos), tuple(pos), 0.0, True, n, new, 0.0, offset,
                                      za_machine=0.0, zb_machine=0.0, tc=(tool, new),
                                      dwell_s=1.0 if spindle else 0.0))  # dwell scaled in HaasMachine.load
                after_tc = True
            tool = new
            spindle = False
        if "S" in vals:
            rpm = vals["S"]
        if 3 in ms:
            spindle = True
        if 5 in ms:
            spindle = False
        if "F" in vals:
            feed = vals["F"] * k
        if 30 in ms:
            break
        if "A" in vals and not rotary:
            raise ProgramError(f"line {n}: alarm 336 {ALARMS[336]}: an A word with no rotary fitted")
        tgt = [vals[a] * k if a in vals else pos[i] for i, a in enumerate("XYZ")]
        atgt = vals.get("A", apos)
        zfrom = 0.0 if after_tc else None
        if mode in ("G81", "G83", "G73") and any(a in vals for a in "XYZR"):
            if "Z" in vals:
                cyc["z"] = vals["Z"] * k
            if "R" in vals:
                cyc["r"] = vals["R"] * k
            if "z" not in cyc or "r" not in cyc:
                raise ProgramError(f"line {n}: canned cycle without Z and R")
            if not spindle:
                raise ProgramError(f"line {n}: drilling with the spindle off")
            start = pos[2]
            x, y = tgt[0], tgt[1]
            seq = [((x, y, pos[2]), True), ((x, y, cyc["r"]), True), ((x, y, cyc["z"]), False),
                   ((x, y, start if retract == "G98" else cyc["r"]), True)]
            cur = tuple(pos)
            for p, rap in seq:
                if p != cur:
                    motions.append(Motion(cur, p, feed, rap, n, tool, rpm, offset, aa=apos, ab=apos, za_machine=zfrom))
                    zfrom, after_tc = None, False
                cur = p
            pos = list(cur)
            continue
        if any(a in vals for a in "XYZA") and mode in ("G00", "G01"):
            if mode == "G01" and not spindle:
                raise ProgramError(f"line {n}: feed move with the spindle off")
            if mode == "G01" and feed <= 0:
                raise ProgramError(f"line {n}: alarm 320 {ALARMS[320]}")
            motions.append(Motion(tuple(pos), tuple(tgt), feed, mode == "G00", n, tool, rpm, offset,
                                  aa=apos, ab=atgt, za_machine=zfrom))
            after_tc = False
            pos, apos = tgt, atgt
    if not any(m.tc is None and (m.a != m.b or m.aa != m.ab) for m in motions):
        raise ProgramError("no motion in the program")
    return onum, _attach_cuts(motions, cut_map or [])


def _attach_cuts(motions: list[Motion], cut_map: list[dict]) -> list[Motion]:
    out = []
    for m in motions:
        hit = None
        if not m.rapid:
            for c in cut_map:
                if _close(c["a"], m.a) and _close(c["b"], m.b):
                    hit = {k: c[k] for k in ("ap_mm", "ae_frac", "diameter_mm", "material")}
                    break
        out.append(m if hit is None else replace(m, cut=hit))
    return out


def _close(p, q, tol: float = 0.01) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(p, q))


def _hms(s: float, hw: int) -> str:
    """Seconds -> the control's H...H:MM:SS ([OM T9.1]: P.O. TIME 00027:50:59, LAST CYCLE 000:00:00)."""
    s = int(max(0.0, s))
    return f"{s // 3600:0{hw}d}:{s % 3600 // 60:02d}:{s % 60:02d}"


@dataclass
class HaasMachine:
    """Mutable simulator state, guarded by one lock. Reads return copies."""
    spec: MachineSpec = field(default_factory=MachineSpec)
    clock: object = time.monotonic
    speed: float = 1.0  # >1 runs the program faster than real time
    seed: int = 7
    load_noise_pct: float = 0.4
    loop_pause_s: float = 3.0
    mode: str = "MEM"
    alarms: list = field(default_factory=list)
    units: str = "inch"  # Setting 9: what macro variables are reported in (MTConnect is always mm)

    def __post_init__(self) -> None:
        self._lock = threading.Lock()
        self._rng = random.Random(self.seed)
        self.tools = {n: {"length_mm": round(95.0 + 7.5 * n, 4), "length_wear_mm": 0.0,
                          "diameter_mm": d, "diameter_wear_mm": 0.0, "flutes": f}
                      for n, d, f in ((1, 12.7, 3), (2, 6.35, 2), (3, 9.525, 3), (4, 3.175, 2), (5, 5.0, 2),
                                      (6, 19.05, 4), (7, 9.525, 2), (8, 6.6, 2))}  # T7 a 3/8 in spot drill, T8 a 6.6 mm drill
        # work offsets: G54 at the middle of X and Y and 0.8 of Z travel (the VF-2's -381, -203, -406.4),
        # so the demo program fits any travel the spec gives (a Mini Mill's 406 x 356 x 381 too)
        tx, ty, tz = self.spec.travel_mm
        self.offsets = {g: (round(-tx / 2 + 10 * i, 4), round(-ty / 2, 4), round(-0.8 * tz + 5 * i, 4), 0.0, 0.0)
                        for i, g in enumerate(WORK_OFFSETS)}
        self.g52 = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        self.g154 = {p: (0.0,) * 6 for p in range(1, 100)}  # G154 P1-P99 [OM 6.13.7]
        self.parts = 0
        self.parts2 = 0  # M30 counter #2 [OM T9.1 Q403, #3902]
        self.macros: dict[int, float] = {}
        self.settings = {9: 0 if self.units == "inch" else 1, 15: 0, 143: 5051}  # 9: ASSUMED 0 inch / 1 mm
        self.power_on_s = 3600.0 * 1234
        self.motion_s = 3600.0 * 456
        self.tool_changes = 1789  # Q200 [OM T9.1]; a used machine's count, the simulator's own
        self.last_cycle_s = 0.0
        self.prev_cycle_s = 0.0
        self.estop = False
        self.skip = (0.0,) * 6  # #5061-5066: where the last skip (probe) signal happened, work coords [OM]
        self.spindle_tool = 0  # the tool in the spindle when the program starts (0 = empty)
        self.carousel = 1  # the pocket at the change position (umbrella: tool n lives in pocket n)
        self.axis_dir = [0, 0, 0]  # last direction per axis, for lost motion
        self._last_cmd = None
        self._clock0 = self.clock()
        self._program: tuple[int, list[Motion]] | None = None
        self._name = ""
        self._t0: float | None = None
        self._plan: list[tuple[float, Motion]] = []
        self._total = 0.0
        self._paused_until = 0.0
        self._looping = False  # after the first Cycle Start, the operator keeps pressing it
        self._seen = -1  # the last plan index state() saw, to count tool changes as they pass
        self._prev_now: float | None = None
        self._last: dict = self._idle_state()

    # ---- program
    def load(self, text: str, cut_map: list[dict] | None = None, name: str = "") -> None:
        pockets = None if self.spec.changer == "manual" else self.spec.tool_pockets
        onum, motions = read_program(text, cut_map, pockets=pockets, rotary=bool(self.spec.rotary))
        with self._lock:
            s = self.spec
            plan, t = [], 0.0
            for m in motions:
                if m.tc is not None:
                    # tool-to-tool, plus the chip-to-chip difference when the spindle was cutting [UK]
                    m = replace(m, dwell_s=s.tool_to_tool_s + (s.chip_to_chip_s - s.tool_to_tool_s) * m.dwell_s)
                    plan.append((t, m))
                    t += m.dwell_s
                    continue
                a, b = self._resolve(m)
                d = math.dist(a, b)
                f = s.rapid_mm_min if m.rapid else min(m.feed, s.max_cut_mm_min)
                dt = d / f * 60.0 if f > 0 else 0.0
                if m.ab != m.aa:  # the rotary's own rate limit [UK HRT160]; F on an A-only move is deg/min
                    da = abs(m.ab - m.aa)
                    dt = max(dt, da / s.rotary_max_dps)
                    if d == 0 and not m.rapid and m.feed > 0:
                        dt = max(dt, da / m.feed * 60.0)
                plan.append((t, m))
                t += dt
            self._program, self._name = (onum, [m for _, m in plan]), name
            self._plan, self._total = plan, t
            self._t0 = None
            self._seen = -1

    def _resolve(self, m: Motion) -> tuple[tuple, tuple]:
        """Work-coordinate ends of a motion, with any machine-Z end turned into work Z."""
        o = self.offsets[m.offset]
        tl = self._tlen(m.tool)
        a, b = list(m.a), list(m.b)
        if m.za_machine is not None:
            a[2] = m.za_machine - o[2] - tl
        if m.zb_machine is not None:
            b[2] = m.zb_machine - o[2] - tl
        return tuple(a), tuple(b)

    def _tlen(self, tool: int) -> float:
        t = self.tools.get(tool)
        return (t["length_mm"] + t["length_wear_mm"]) if (tool and t) else 0.0

    def cycle_start(self) -> None:
        with self._lock:
            if self._program is None:
                raise ProgramError("no program loaded")
            if self.alarms:
                raise ProgramError("alarm active")
            if self.mode != "MEM":
                raise ProgramError(f"mode {self.mode}: programs run in MEM")
            self._t0 = self.clock()
            self._looping = True

    def set_alarm(self, code: int, text: str | None = None) -> None:
        with self._lock:
            self._alarm(code, text)

    def _alarm(self, code: int, text: str | None = None) -> None:
        if any(a["code"] == int(code) for a in self.alarms):
            return
        self.alarms = [*self.alarms, {"code": int(code), "text": str(text or ALARMS.get(int(code), "ALARM"))}]
        self._t0 = None

    def clear_alarms(self) -> None:
        with self._lock:
            self.alarms = [a for a in self.alarms if a["code"] == 107] if self.estop else []

    def reset(self) -> None:
        """[RESET]: removes one alarm from the list [SM alarm display]. 107 stays while the
        E-stop is still pressed."""
        with self._lock:
            keep = [a for a in self.alarms if self.estop and a["code"] == 107]
            rest = [a for a in self.alarms if a not in keep]
            self.alarms = keep + rest[1:]

    def press_estop(self) -> None:
        """[EMERGENCY STOP]: all motion stops, servos off: 107, then 102 SERVOS OFF [SM]."""
        with self._lock:
            self.estop = True
            self._alarm(107)
            self._alarm(102)
            self._looping = False

    def release_estop(self) -> None:
        with self._lock:
            self.estop = False

    def set_mode(self, mode: str) -> None:
        mode = mode.upper()
        if mode not in MODES:
            raise ValueError(f"mode {mode!r}: one of {', '.join(MODES)}")
        with self._lock:
            self.mode = mode
            if mode != "MEM":
                self._t0, self._looping = None, False

    def probe_hit(self, work: tuple[float, ...]) -> None:
        """A skip signal (G31/G36 probe touch) at this work position: #5061-5066 [OM]."""
        with self._lock:
            self.skip = tuple((list(work) + [0.0] * 6)[:6])

    # ---- state
    def _idle_state(self) -> dict:
        return {"execution": "READY", "line": 0, "work": (0.0, 0.0, 25.0), "a": 0.0,
                "machine": self._mpos((0.0, 0.0, 25.0), "G54", 0), "tool": self.spindle_tool, "rpm": 0.0,
                "load_pct": 0.0, "feed": 0.0, "offset": "G54", "cut": None, "changer": self._changer_idle()}

    def _changer_idle(self) -> dict:
        return {"kind": self.spec.changer, "pockets": self.spec.tool_pockets, "phase": "idle", "u": 0.0,
                "pocket": self.carousel, "from": None, "to": None}

    def _mpos(self, w, offset: str, tool: int) -> tuple:
        o = self.offsets[offset]
        return (round(w[0] + o[0], 4), round(w[1] + o[1], 4), round(w[2] + o[2] + self._tlen(tool), 4))

    def state(self) -> dict:
        """Where the machine is now (advances the program on the clock)."""
        with self._lock:
            now = self.clock()
            if self._t0 is None:
                if self._looping and not self.alarms and now >= self._paused_until and self.mode == "MEM":
                    self._t0 = now  # the operator presses Cycle Start again
                    self._seen = -1
                else:
                    self._prev_now = None
                    st = {**self._last, "execution": "STOPPED" if self.alarms else self._last["execution"],
                          "rpm": 0.0, "load_pct": 0.0, "feed": 0.0}
                    return self._finish(st)
            t = (now - self._t0) * self.speed
            if self._prev_now is not None:
                self.motion_s += max(0.0, now - self._prev_now)  # cycle-start (motion) time [OM Q301]
            self._prev_now = now
            if t >= self._total:
                self._count_changes(len(self._plan) - 1)
                self.parts += 1
                self.parts2 += 1
                self.prev_cycle_s, self.last_cycle_s = self.last_cycle_s, self._total
                self._t0, self._paused_until = None, now + self.loop_pause_s
                self._seen, self._prev_now = -1, None
                last = self._plan[-1][1]
                w = self._resolve(last)[1]
                st = {**self._idle_state(), "execution": "PROGRAM_COMPLETED", "line": last.line, "work": w,
                      "a": last.ab, "machine": self._mpos(w, last.offset, last.tool), "tool": last.tool}
                return self._finish(st)
            i = max(j for j, (t0, _) in enumerate(self._plan) if t0 <= t)
            self._count_changes(i)
            t0, m = self._plan[i]
            nxt = self._plan[i + 1][0] if i + 1 < len(self._plan) else self._total
            u = 0.0 if nxt <= t0 else min(1.0, (t - t0) / (nxt - t0))
            a, b = self._resolve(m)
            w = tuple(p + (q - p) * u for p, q in zip(a, b))
            mpos = self._mpos(w, m.offset, m.tool)
            if self._overtravel(mpos):
                return self._finish({**self._last, "execution": "STOPPED", "rpm": 0.0, "load_pct": 0.0, "feed": 0.0})
            changer = self._changer_idle()
            if m.tc is not None:
                changer = self._changer_at(m.tc, u)
                self.spindle_tool = m.tc[1] if u >= 0.5 else m.tc[0]
            else:
                self.spindle_tool = m.tool
            feed = self.spec.rapid_mm_min if m.rapid else m.feed
            st = {"execution": "ACTIVE", "line": m.line, "work": w, "a": m.aa + (m.ab - m.aa) * u, "machine": mpos,
                  "tool": self.spindle_tool if m.tc else m.tool, "rpm": 0.0 if m.tc or m.zb_machine is not None else m.rpm,
                  "feed": 0.0 if m.tc else feed, "offset": m.offset, "cut": m.cut, "changer": changer,
                  "load_pct": self._load(m)}
            return self._finish(st)

    def _overtravel(self, mpos: tuple) -> bool:
        """A move past the travel: alarm 316-318 [SM], the program stops."""
        for i, (v, lim) in enumerate(zip(mpos, self.spec.travel_mm)):
            if v > 1e-6 or v < -lim - 1e-6:
                self._alarm(316 + i)
                self._looping = False
                return True
        return False

    def _changer_at(self, tc: tuple[int, int], u: float) -> dict:
        """Where the umbrella is inside a change: slide in, release (Z up off the holder), index the
        carousel the short way to the new pocket, clamp, slide out. Haas's ATC FWD/REV turn it both
        ways [OM 4.13]; shortest path is ASSUMED. Tool n lives in pocket n (umbrella). A side-mount
        changer (spec.changer "side_mount", the Super Mini Mill's 30+1) reports the same five phases
        inside its own published tool-to-tool time: an ASSUMED stand-in for the arm's grip, pull, swap,
        insert and return (no public source times them)."""
        n = self.spec.tool_pockets
        if self.spec.changer == "manual" or n < 1:  # no changer to move: the operator's change, reported idle
            return {**self._changer_idle(), "from": tc[0], "to": tc[1]}
        src = tc[0] or self.carousel
        dst = tc[1]
        acc = 0.0
        for name, frac in CHANGER_PHASES:
            if u <= acc + frac or name == "slide_out":
                v = min(1.0, max(0.0, (u - acc) / frac))
                step = ((dst - src + n // 2) % n) - n // 2  # signed pockets, the short way
                pocket = src if name in ("slide_in", "release") else dst if name != "index" else src + step * v
                if name == "slide_out" and v >= 1.0:
                    self.carousel = dst
                return {"kind": self.spec.changer, "pockets": n, "phase": name, "u": round(v, 4),
                        "pocket": round(((pocket - 1) % n) + 1, 4), "from": tc[0], "to": dst}
            acc += frac
        return self._changer_idle()

    def _count_changes(self, i: int) -> None:
        if i <= self._seen:
            return
        for j in range(self._seen + 1, i + 1):
            m = self._plan[j][1]
            if m.tc is not None:
                self.tool_changes += 1
                self.carousel = m.tc[1]
        self._seen = i

    def _finish(self, st: dict) -> dict:
        st = {**st, "program": f"O{self._program[0]:05d}" if self._program else "", "program_name": self._name,
              "parts": self.parts, "alarms": list(self.alarms), "mode": self.mode, "estop": self.estop}
        st["actual"] = self._actual(st["machine"])
        self._last = st
        return dict(st)

    def _actual(self, cmd: tuple) -> tuple:
        """Measured position: the command less half the lost-motion band on the side the axis last
        came from (the play is taken up in the direction of travel). 0 band = exact."""
        if self._last_cmd is not None:
            for i in range(3):
                d = cmd[i] - self._last_cmd[i]
                if abs(d) > 1e-6:
                    self.axis_dir[i] = 1 if d > 0 else -1
        self._last_cmd = cmd
        return tuple(round(c - self.axis_dir[i] * self.spec.lost_motion_um[i] / 2000.0, 4) for i, c in enumerate(cmd))

    def _load(self, m: Motion) -> float:
        rpm = 0.0 if m.tc else m.rpm
        idle_w = 150.0 + 450.0 * (rpm / self.spec.max_rpm)
        cut_w = 0.0
        if m.cut and not m.rapid:
            c = m.cut
            mrr = c["ap_mm"] * c["ae_frac"] * c["diameter_mm"] * m.feed / 60.0  # mm^3/s
            cut_w = dict(self.spec.true_kc_n_mm2).get(c["material"], 1000.0) * mrr / 1000.0  # N/mm^2 * mm^3/s = mW
        pct = 100.0 * (idle_w + cut_w) / self.spec.rated_power_w
        return max(0.0, round(pct + self._rng.gauss(0.0, self.load_noise_pct), 1))

    # ---- MDC counters and timers [OM T9.1]
    def counters(self, st: dict | None = None) -> dict:
        st = st or self.state()
        with self._lock:
            now = self.clock()
            cur = (now - self._t0) * self.speed if self._t0 is not None else 0.0
            return {"tool_changes": self.tool_changes, "power_on": _hms(self.power_on_s + now - self._clock0, 5),
                    "motion": _hms(self.motion_s, 5), "last_cycle": _hms(self.last_cycle_s, 3),
                    "prev_cycle": _hms(self.prev_cycle_s, 3), "parts": self.parts, "parts2": self.parts2,
                    "current_part_s": cur, "power_on_s": self.power_on_s + now - self._clock0}

    # ---- macro / system variables (Haas mill NGC numbering [OM 6.13.7])
    def tool_table(self) -> dict:
        with self._lock:
            return {n: dict(t) for n, t in self.tools.items()}

    def work_offsets(self) -> dict:
        with self._lock:
            return dict(self.offsets)

    def _len(self, mm: float) -> float:
        return round(mm / MM_PER_INCH, 6) if self.units == "inch" else round(mm, 6)

    @staticmethod
    def _global(var: int) -> int | None:
        """The storage key of a global: legacy #100-199, #500-699, #800-999 are #10100... [OM]."""
        if 100 <= var <= 199 or 500 <= var <= 699 or 800 <= var <= 999:
            return 10000 + var
        if 10000 <= var <= 10999:
            return var
        return None

    def _offset_row(self, var: int) -> tuple[tuple, int] | None:
        """(the offset's 6 values, axis index) for a work-offset variable, else None."""
        if 5201 <= var <= 5206:
            return self.g52, var - 5201
        if 5221 <= var <= 5346:
            i, j = divmod(var - 5221, 20)
            if i < len(WORK_OFFSETS) and j < 6:
                return (*self.offsets[WORK_OFFSETS[i]], 0.0), j
        for base, first, last in ((7001, 1, 20), (14001, 1, 20), (14401, 21, 99)):
            if base <= var < base + 20 * (last - first + 1):
                i, j = divmod(var - base, 20)
                if j < 6:
                    return self.g154[first + i], j
        return None

    def read_var(self, var: int, st: dict | None = None) -> float | None:
        """Haas mill NGC variable numbering [OM 6.13.7]. None = cannot be read."""
        st = st or self.state()
        moving = st["execution"] == "ACTIVE"
        cnt = self.counters(st) if var in (3020, 3023, 3024, 3025) else None
        with self._lock:
            if 5021 <= var <= 5026 or 5041 <= var <= 5046:
                if moving:
                    return None  # "Values CANNOT be read while the machine is in motion" [OM]
                j = (var - 5021) if var < 5041 else (var - 5041)
                if j == 3:
                    return round(float(st.get("a", 0.0)), 6) if self.spec.rotary else 0.0
                if j > 3:
                    return 0.0
                src = st["machine"] if var < 5041 else st["work"]
                return self._len(src[j])
            if 5061 <= var <= 5066:  # readable in motion [OM]
                v = self.skip[var - 5061]
                return self._len(v) if var < 5064 else v
            if 5081 <= var <= 5086:  # current tool length compensation, Z only on a mill [OM]
                return self._len(self._tlen(st["tool"])) if var == 5083 else 0.0
            row = self._offset_row(var)
            if row is not None:
                vals, j = row
                return self._len(vals[j]) if j < 3 else vals[j]
            if 1601 <= var <= 1800:
                t = self.tools.get(var - 1600)
                return float(t.get("flutes", 0)) if t else 0.0
            if 2001 <= var <= 2800:
                kind, n = divmod(var - 2001, 200)
                t = self.tools.get(n + 1)
                if t is None:
                    return 0.0
                key = ("length_mm", "length_wear_mm", "diameter_mm", "diameter_wear_mm")[kind]
                return self._len(t[key])
            if var == 3001:
                return float(int((self.clock() - self._clock0) * 1000))
            if var == 3020:
                return round(cnt["power_on_s"], 3)
            if var == 3023:
                return round(cnt["current_part_s"], 3)
            if var == 3024:
                return round(self.last_cycle_s, 3)
            if var == 3025:
                return round(self.prev_cycle_s, 3)
            if var == 3026:
                return float(st["tool"])
            if var == 3027:
                return float(round(st["rpm"]))
            if var == 3901:
                return float(self.parts)
            if var == 3902:
                return float(self.parts2)
            if var == 1098:
                return float(st["load_pct"])
            if var == 32014:
                return float(self.spec.serial) if self.spec.serial.isdigit() else None
            if 20000 <= var < 30000:
                v = self.settings.get(var - 20000)
                return None if v is None else float(v)
            if 1 <= var <= 33:
                return self.macros.get(var, 0.0)
            g = self._global(var)
            if g is not None:
                return self.macros.get(g, 0.0)
            return None

    def writable(self, var: int) -> bool:
        """E commands write #1-33, 100-199, 500-699 (not 550-580 when a probing system is fitted),
        800-999 and #2001-2800 [OM 9.2.11]; the NGC numbers of the same globals (#10100...) too."""
        legacy = var - 10000 if 10100 <= var <= 10999 else var
        if 1 <= legacy <= 33 or 100 <= legacy <= 199 or 800 <= legacy <= 999 or 2001 <= legacy <= 2800:
            return True
        if 500 <= legacy <= 699:
            return not (self.spec.probe and 550 <= legacy <= 580)
        return False

    def write_var(self, var: int, value: float) -> None:
        """What a real control does with an E command (the adapter never sends one; tests prove it)."""
        with self._lock:
            if not self.writable(var):
                raise KeyError(var)
            if 2001 <= var <= 2800:
                kind, n = divmod(var - 2001, 200)
                key = ("length_mm", "length_wear_mm", "diameter_mm", "diameter_wear_mm")[kind]
                t = self.tools.setdefault(n + 1, {"length_mm": 0.0, "length_wear_mm": 0.0, "diameter_mm": 0.0,
                                                  "diameter_wear_mm": 0.0, "flutes": 0})
                t[key] = float(value) * (MM_PER_INCH if self.units == "inch" else 1.0)
                return
            self.macros[self._global(var) or var] = float(value)
