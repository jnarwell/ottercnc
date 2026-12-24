"""The simulated Haas VF-2's state: identity, tool table, work offsets, a program running on a
clock, and a spindle load that answers the cut. haas_sim.py serves it over MTConnect and MDC;
nothing here knows a wire format.

The machine runs one Haas program (our post's dialect: G00/G01, G81/G83/G73 with G98/G99, G43,
G54-G59, T M06, S M03/M05, M07/M08/M09, G28 G91 Z0, M30) in a loop, as an operator pressing
Cycle Start again would, counting parts. Spindle load:

    load % = 100 * (idle(rpm) + Kc * MRR) / rated power,   MRR = ap * ae * D * feed / 60

with ap/ae/D from the program's cut map (the same sidecar the post writes) and Kc per material
the simulator's hidden truth, so passive learning can be checked against a known answer.

Coordinates: Haas machine coordinates are 0 at home and negative into the travel. A tool tip at
work position W sits at machine W + work offset (+ tool length on Z).
"""
from __future__ import annotations

import math
import random
import re
import threading
import time
from dataclasses import dataclass, field

MM_PER_INCH = 25.4
WORK_OFFSETS = ("G54", "G55", "G56", "G57", "G58", "G59")


@dataclass(frozen=True)
class MachineSpec:
    """VF-2 values from the Haas VF-2 spec sheet (haascnc.com, VF-2 page, read 2026-12-21)."""
    model: str = "VF-2"
    travel_mm: tuple[float, float, float] = (762.0, 406.0, 508.0)  # 30 x 16 x 20 in
    max_rpm: float = 8100.0
    rated_power_w: float = 22400.0  # 30 hp peak
    rapid_mm_min: float = 25400.0  # 1000 ipm
    max_cut_mm_min: float = 16510.0  # 650 ipm
    tool_pockets: int = 20
    serial: str = "1234567"  # a simulator's serial, never a real machine's
    software: str = "100.24.000.1012"  # assumed shape of an NGC version string
    true_kc_n_mm2: tuple = (("6061", 750.0), ("1018", 2000.0), ("304", 2400.0))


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


class ProgramError(ValueError):
    pass


_WORD = re.compile(r"([A-Z])\s*([-+]?\d*\.?\d+)")


def read_program(text: str, cut_map: list[dict] | None = None) -> tuple[int, list[Motion]]:
    """Our post's dialect -> (O-number, motions). Anything else is refused: the simulator runs
    what we write, and a real control would alarm on the same mistakes."""
    onum, motions = 0, []
    pos = [0.0, 0.0, 25.0]
    k = 1.0
    mode, retract, tool, rpm, offset, feed = "G00", "G98", 0, 0.0, "G54", 0.0
    spindle = False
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
            tool = int(vals["T"])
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
        tgt = [vals[a] * k if a in vals else pos[i] for i, a in enumerate("XYZ")]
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
                    motions.append(Motion(cur, p, feed, rap, n, tool, rpm, offset))
                cur = p
            pos = list(cur)
            continue
        if any(a in vals for a in "XYZ") and mode in ("G00", "G01"):
            if mode == "G01" and not spindle:
                raise ProgramError(f"line {n}: feed move with the spindle off")
            if mode == "G01" and feed <= 0:
                raise ProgramError(f"line {n}: feed move with no F")
            motions.append(Motion(tuple(pos), tuple(tgt), feed, mode == "G00", n, tool, rpm, offset))
            pos = tgt
    if not motions:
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
        out.append(m if hit is None else Motion(m.a, m.b, m.feed, m.rapid, m.line, m.tool, m.rpm, m.offset, hit))
    return out


def _close(p, q, tol: float = 0.01) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(p, q))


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
                          "diameter_mm": d, "diameter_wear_mm": 0.0}
                      for n, d in ((1, 12.7), (2, 6.35), (3, 9.525), (4, 3.175), (5, 5.0), (6, 19.05),
                                   (7, 9.525), (8, 6.6))}   # T7 a 3/8 in spot drill, T8 a 6.6 mm drill (the bracket's holes)
        self.offsets = {g: (-381.0 + 10 * i, -203.0, -406.4 + 5 * i, 0.0, 0.0) for i, g in enumerate(WORK_OFFSETS)}
        self.parts = 0
        self.macros: dict[int, float] = {}
        self.settings = {9: 0 if self.units == "inch" else 1, 143: 5051}  # 9: ASSUMED 0 inch / 1 mm
        self.power_on_s = 3600.0 * 1234
        self.motion_s = 3600.0 * 456
        self.last_cycle_s = 0.0
        self._program: tuple[int, list[Motion]] | None = None
        self._name = ""
        self._t0: float | None = None
        self._plan: list[tuple[float, Motion]] = []
        self._total = 0.0
        self._paused_until = 0.0
        self._looping = False  # after the first Cycle Start, the operator keeps pressing it
        self._last: dict = self._idle_state()

    # ---- program
    def load(self, text: str, cut_map: list[dict] | None = None, name: str = "") -> None:
        onum, motions = read_program(text, cut_map)
        with self._lock:
            self._program, self._name = (onum, motions), name
            self._plan, t = [], 0.0
            for m in motions:
                d = math.dist(m.a, m.b)
                f = self.spec.rapid_mm_min if m.rapid else min(m.feed, self.spec.max_cut_mm_min)
                dt = d / f * 60.0 if f > 0 else 0.0
                self._plan.append((t, m))
                t += dt
            self._total = t
            self._t0 = None

    def cycle_start(self) -> None:
        with self._lock:
            if self._program is None:
                raise ProgramError("no program loaded")
            if self.alarms:
                raise ProgramError("alarm active")
            self._t0 = self.clock()
            self._looping = True

    def set_alarm(self, code: int, text: str) -> None:
        with self._lock:
            self.alarms = [*self.alarms, {"code": int(code), "text": str(text)}]
            self._t0 = None

    def clear_alarms(self) -> None:
        with self._lock:
            self.alarms = []

    # ---- state
    def _idle_state(self) -> dict:
        return {"execution": "READY", "line": 0, "work": (0.0, 0.0, 25.0), "machine": self._mpos((0.0, 0.0, 25.0), "G54", 0),
                "tool": 0, "rpm": 0.0, "load_pct": 0.0, "feed": 0.0, "offset": "G54", "cut": None}

    def _mpos(self, w, offset: str, tool: int) -> tuple:
        o = self.offsets[offset]
        tl = self.tools.get(tool, {}).get("length_mm", 0.0) if tool else 0.0
        return (round(w[0] + o[0], 4), round(w[1] + o[1], 4), round(w[2] + o[2] + tl, 4))

    def state(self) -> dict:
        """Where the machine is now (advances the program on the clock)."""
        with self._lock:
            now = self.clock()
            if self._t0 is None:
                if self._looping and not self.alarms and now >= self._paused_until:
                    self._t0 = now  # the operator presses Cycle Start again
                else:
                    st = {**self._last, "execution": "STOPPED" if self.alarms else self._last["execution"],
                          "rpm": 0.0, "load_pct": 0.0, "feed": 0.0}
                    return self._finish(st)
            t = (now - self._t0) * self.speed
            if t >= self._total:
                self.parts += 1
                self.last_cycle_s = self._total
                self._t0, self._paused_until = None, now + self.loop_pause_s
                last = self._plan[-1][1]
                st = {**self._idle_state(), "execution": "PROGRAM_COMPLETED", "line": last.line,
                      "work": last.b, "machine": self._mpos(last.b, last.offset, last.tool), "tool": last.tool}
                return self._finish(st)
            i = max(j for j, (t0, _) in enumerate(self._plan) if t0 <= t)
            t0, m = self._plan[i]
            nxt = self._plan[i + 1][0] if i + 1 < len(self._plan) else self._total
            u = 0.0 if nxt <= t0 else min(1.0, (t - t0) / (nxt - t0))
            w = tuple(a + (b - a) * u for a, b in zip(m.a, m.b))
            feed = self.spec.rapid_mm_min if m.rapid else m.feed
            st = {"execution": "ACTIVE", "line": m.line, "work": w, "machine": self._mpos(w, m.offset, m.tool),
                  "tool": m.tool, "rpm": m.rpm, "feed": feed, "offset": m.offset, "cut": m.cut,
                  "load_pct": self._load(m)}
            return self._finish(st)

    def _finish(self, st: dict) -> dict:
        st = {**st, "program": f"O{self._program[0]:05d}" if self._program else "", "program_name": self._name,
              "parts": self.parts, "alarms": list(self.alarms), "mode": self.mode}
        self._last = st
        return dict(st)

    def _load(self, m: Motion) -> float:
        idle_w = 150.0 + 450.0 * (m.rpm / self.spec.max_rpm)
        cut_w = 0.0
        if m.cut and not m.rapid:
            c = m.cut
            mrr = c["ap_mm"] * c["ae_frac"] * c["diameter_mm"] * m.feed / 60.0  # mm^3/s
            cut_w = dict(self.spec.true_kc_n_mm2).get(c["material"], 1000.0) * mrr / 1000.0  # N/mm^2 * mm^3/s = mW
        pct = 100.0 * (idle_w + cut_w) / self.spec.rated_power_w
        return max(0.0, round(pct + self._rng.gauss(0.0, self.load_noise_pct), 1))

    # ---- macro / system variables (Haas mill numbering; see haas_vars.py)
    def tool_table(self) -> dict:
        with self._lock:
            return {n: dict(t) for n, t in self.tools.items()}

    def work_offsets(self) -> dict:
        with self._lock:
            return dict(self.offsets)

    def _len(self, mm: float) -> float:
        return round(mm / MM_PER_INCH, 6) if self.units == "inch" else round(mm, 6)

    def read_var(self, var: int, st: dict | None = None) -> float | None:
        """Haas mill NGC variable numbering [Operator's Manual 6.49]. None = cannot be read."""
        st = st or self.state()
        moving = st["execution"] == "ACTIVE"
        with self._lock:
            if 5021 <= var <= 5023 or 5041 <= var <= 5043:
                if moving:
                    return None  # "Values CANNOT be read while the machine is in motion" [M]
                src, i = (st["machine"], var - 5021) if var < 5041 else (st["work"], var - 5041)
                return self._len(src[i])
            if 5221 <= var <= 5346:
                i, j = divmod(var - 5221, 20)
                if i < len(WORK_OFFSETS) and j < 6:
                    v = (*self.offsets[WORK_OFFSETS[i]], 0.0)[j]
                    return self._len(v) if j < 3 else v
                return None
            if 2001 <= var <= 2800:
                kind, n = divmod(var - 2001, 200)
                t = self.tools.get(n + 1)
                if t is None:
                    return 0.0
                key = ("length_mm", "length_wear_mm", "diameter_mm", "diameter_wear_mm")[kind]
                return self._len(t[key])
            if var == 3026:
                return float(st["tool"])
            if var == 3027:
                return float(round(st["rpm"]))
            if var == 1098:
                return float(st["load_pct"])
            if 20000 <= var < 30000:
                v = self.settings.get(var - 20000)
                return None if v is None else float(v)
            if 1 <= var <= 33 or 100 <= var <= 999 or 10000 <= var <= 10999:
                return self.macros.get(var, 0.0)
            return None

    def write_var(self, var: int, value: float) -> None:
        """What a real control does with ?E (the adapter never sends one; tests prove it)."""
        with self._lock:
            if not (1 <= var <= 33 or 100 <= var <= 999 or 10000 <= var <= 10999):
                raise KeyError(var)
            self.macros[var] = float(value)
