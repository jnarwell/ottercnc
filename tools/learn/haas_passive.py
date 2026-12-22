"""Passive learning on a Haas: spindle load during the machinist's own programs, against the cut
Studio knows from the program, gives the specific cutting force per material and tool.

    P_cut = Kc * MRR,  MRR = ap * ae * D * feed / 60   (mm^3/s; Kc in N/mm^2 = mJ/mm^3,
                                                          so Kc = 1000 * P_cut[W] / MRR)
    P_cut = (load % - idle load % at that rpm) / 100 * rated spindle power

Where things come from:
  program, machine position, rpm, execution  MTConnect (controllers.haas.HaasReader.snapshot)
  spindle load %                             MDC #1098 (the captured MTConnect agent has none)
  ap, ae, D, feed, material, tool            the cut map saved beside a program Studio wrote
                                             (machines/<id>/programs/O01234.cut.json)
  work offset, tool length                   the control read on connect (control.json)
  idle load                                  this same stream: moments the spindle turns at that
                                             rpm while the tool is above the work

Labels: every fit carries n, its spread and a confidence low | medium | high. Only medium and
high reach the profile, always as "estimated" (spindle load is an indirect reading), and never
over a key a dedicated test measured. Known limits, said so in the fit: feed and spindle
overrides are not read (100 % assumed); a cut lighter than ~1 % of spindle rating is lost in the
load's resolution and stays "low".
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import statistics
from pathlib import Path

from learn import profile as P

KEY = "cut_force_k_n_per_mm2"
MATCH_MM = 0.5  # the tool must be this close to a cutting move of the program
EDGE = 0.1  # skip the first and last 10 % of a move (entry and exit transients)
RPM_BAND = 0.05
MIN_SIGNAL_PCT = 1.0
TOO_LIGHT_N = 15  # samples after which a load that small is the cuts, not too little data
MAX_SAMPLES = 4000
# the profile takes one passive snapshot a day at most (with the 2-sigma rule below), so a plan made
# in the morning is still writable in the afternoon and the machine does not recalibrate mid-job
SNAPSHOT_GAP = dt.timedelta(hours=24)


def programs_dir(machine_id: str, root: Path | None = None) -> Path:
    return P.machine_dir(machine_id, root) / "programs"


def save_cut_map(machine_id: str, number: int, cuts: list[dict], work_offset: str, root: Path | None = None,
                 name: str = "") -> Path:
    d = programs_dir(machine_id, root)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"O{int(number):05d}.cut.json"
    P.write_json(p, {"program": f"O{int(number):05d}", "name": name, "work_offset": work_offset, "units": "mm",
                     "coords": "work", "saved": dt.datetime.now().isoformat(timespec="seconds"), "cuts": cuts})
    return p


def load_programs(machine_id: str, root: Path | None = None) -> dict[str, dict]:
    out = {}
    d = programs_dir(machine_id, root)
    for f in sorted(d.glob("O*.cut.json")) if d.exists() else []:
        try:
            out[f.name.split(".")[0]] = json.loads(f.read_text())
        except ValueError:
            continue
    return out


def program_number(name: str | None) -> str | None:
    """'O01234 SIM SIDE CUTS', 'O01234.nc', '1234.nc' -> 'O01234'."""
    s = str(name or "").strip()
    m = re.match(r"^O?(\d{1,5})(?:\.nc)?(?:\s|$)", s, re.I) or re.search(r"\bO(\d{4,5})\b", s, re.I)
    return f"O{int(m.group(1)):05d}" if m else None


def _seg_param(p, a, b) -> tuple[float, float]:
    ab = [b[i] - a[i] for i in range(3)]
    L2 = sum(v * v for v in ab)
    if L2 == 0:
        return 0.0, math.dist(p, a)
    t = max(0.0, min(1.0, sum((p[i] - a[i]) * ab[i] for i in range(3)) / L2))
    q = [a[i] + t * ab[i] for i in range(3)]
    return t, math.dist(p, q)


class PassiveLearner:
    def __init__(self, machine_id: str, root: Path | None = None, *, rated_power_w: float,
                 control: dict | None = None, programs: dict | None = None) -> None:
        self.machine_id, self.root = machine_id, root
        self.rated_power_w = float(rated_power_w)
        self.control = control or {}
        self.programs = programs if programs is not None else load_programs(machine_id, root)
        self.idle: list[tuple[float, float]] = []  # (rpm, load %)
        self.samples: dict[str, list[float]] = {}
        self.signal: dict[str, list[float]] = {}
        self.skipped = {"no_program": 0, "no_match": 0, "no_idle": 0}
        self.snapshot_at: str | None = None
        self._restore()

    # ---- one snapshot
    def _work(self, mpos, offset: str, tool: int | None):
        o = (self.control.get("work_offsets") or {}).get(offset)
        t = (self.control.get("tool_table") or {}).get(str(tool)) if tool else None
        if not o or t is None or None in o:
            return None
        tl = (t.get("length_mm") or 0.0) + (t.get("length_wear_mm") or 0.0)
        return (mpos[0] - o[0], mpos[1] - o[1], mpos[2] - o[2] - tl)

    def feed(self, snap: dict) -> dict | None:
        """Use one snapshot if it says something. Returns the sample recorded, if any."""
        if snap.get("state") != "Run" or not snap.get("rpm") or snap.get("load_pct") is None or not snap.get("machine_mm"):
            return None
        prog = self.programs.get(program_number(snap.get("program")) or "")
        if prog is None:
            self.skipped["no_program"] += 1
            return None
        w = self._work(snap["machine_mm"], prog.get("work_offset", "G54"), snap.get("tool"))
        if w is None:
            return None
        rpm, load = float(snap["rpm"]), float(snap["load_pct"])
        hit = None
        for c in prog["cuts"]:
            if c.get("tool") not in (None, snap.get("tool")):
                continue
            t, d = _seg_param(w, c["a"], c["b"])
            if d <= MATCH_MM and EDGE <= t <= 1 - EDGE:
                hit = c
                break
        if hit is None:
            if w[2] > 0.5:  # spindle turning above the work: the idle reference
                self.idle.append((rpm, load))
                self.idle = self.idle[-MAX_SAMPLES:]
            else:
                self.skipped["no_match"] += 1
            return None
        idle = self.idle_at(rpm)
        if idle is None:
            self.skipped["no_idle"] += 1
            return None
        mrr = hit["ap_mm"] * hit["ae_frac"] * hit["diameter_mm"] * hit["feed_mm_min"] / 60.0
        if mrr <= 0:
            return None
        kc = 1000.0 * (load - idle) / 100.0 * self.rated_power_w / mrr  # W -> N mm/s
        # the plan's tool, else T<n>: the key a Haas's own tool library (intent.toollib, from the
        # control's tool table) gives that tool, so plans for this machine use what was learned
        key = f"{hit.get('material') or '?'}|{hit.get('plan_tool') or 'T%s' % hit.get('tool')}"
        self.samples.setdefault(key, []).append(round(kc, 2))
        self.signal.setdefault(key, []).append(round(load - idle, 3))
        self.samples[key] = self.samples[key][-MAX_SAMPLES:]
        self.signal[key] = self.signal[key][-MAX_SAMPLES:]
        return {"key": key, "kc": kc, "load": load, "idle": idle}

    def idle_at(self, rpm: float) -> float | None:
        vals = [ld for r, ld in self.idle if abs(r - rpm) <= RPM_BAND * max(rpm, 1.0)]
        return statistics.median(vals) if len(vals) >= 3 else None

    # ---- the fit
    def fit(self) -> dict[str, dict]:
        out = {}
        for key, xs in self.samples.items():
            n = len(xs)
            if n < 3:
                out[key] = {"n": n, "confidence": "low", "kc_n_mm2": None, "why": "fewer than 3 samples"}
                continue
            med = statistics.median(xs)
            mad = statistics.median(abs(x - med) for x in xs) * 1.4826
            se = 1.2533 * mad / math.sqrt(n)
            rel = se / abs(med) if med else math.inf
            sig = statistics.median(self.signal.get(key) or [0.0])
            light = med <= 0 or sig < MIN_SIGNAL_PCT
            if light:
                conf, why = "low", f"cut load {sig:.1f} % above idle: too light for spindle load to resolve"
            elif n >= 40 and rel <= 0.03:
                conf, why = "high", ""
            elif n >= 15 and rel <= 0.08:
                conf, why = "medium", ""
            else:
                conf, why = "low", f"{n} samples, +/-{rel * 100:.0f} %"
            out[key] = {"kc_n_mm2": round(med, 1), "sigma_n_mm2": round(se, 1), "n": n, "spread_rel": round(mad / med, 3) if med else None,
                        "confidence": conf, "why": why, "assumes": "100 % feed and spindle override",
                        # enough samples to be sure the cuts themselves are too light: more of them will not help
                        "too_light": bool(light and n >= TOO_LIGHT_N), "signal_pct": round(sig, 2)}
        return out

    # ---- persistence
    def _path(self) -> Path:
        return P.machine_dir(self.machine_id, self.root) / "passive.json"

    def _restore(self) -> None:
        try:
            d = json.loads(self._path().read_text())
        except (OSError, ValueError):
            return
        self.idle = [tuple(x) for x in d.get("idle", [])]
        self.samples = {k: list(v) for k, v in (d.get("samples") or {}).items()}
        self.signal = {k: list(v) for k, v in (d.get("signal") or {}).items()}
        self.snapshot_at = d.get("snapshot_at")

    def save(self, now: dt.datetime | None = None) -> dict:
        """passive.json, and the profile when a fit is good enough. Returns the fit."""
        now = now or dt.datetime.now()
        fit = self.fit()
        if self._to_profile(fit, now):
            self.snapshot_at = now.isoformat(timespec="seconds")
        P.write_json(self._path(), {"updated": now.isoformat(timespec="seconds"), "fit": fit,
                                    "idle": self.idle[-MAX_SAMPLES:], "samples": self.samples, "signal": self.signal,
                                    "skipped": self.skipped, "snapshot_at": self.snapshot_at})
        return fit

    def _to_profile(self, fit: dict, now: dt.datetime) -> bool:
        """At most one snapshot per SNAPSHOT_GAP: the profile is a periodic snapshot of what the
        machinist's own cuts show, not a calibration that moves while a job is planned. Every write
        is a history line (before and after), so any snapshot can be undone."""
        if self.snapshot_at:
            try:
                if now - dt.datetime.fromisoformat(self.snapshot_at) < SNAPSHOT_GAP:
                    return False
            except ValueError:
                pass
        good = {k: v for k, v in fit.items() if v["confidence"] in ("medium", "high")}
        if not good:
            return False
        prof = P.load_profile(self.machine_id, self.root)
        cur = prof["params"][KEY]
        if cur["confidence"] == "measured":
            return  # a dedicated test measured it: spindle load does not overrule that
        old = cur["value"] or {}
        # only a change the data can tell apart (more than two standard errors, about 95 %) reaches
        # the profile: each write changes the profile's fingerprint, and a plan solved before it
        # can no longer be written, so a median drifting by a few N/mm^2 must not rewrite it
        moved = {k: v for k, v in good.items()
                 if k not in old or abs(v["kc_n_mm2"] - float(old[k])) > 2.0 * max(v["sigma_n_mm2"], 1e-9)}
        if not moved:
            return False
        good = moved
        kmap = {**old, **{k: v["kc_n_mm2"] for k, v in good.items()}}
        if kmap == cur["value"]:
            return False
        n = sum(v["n"] for v in good.values())
        sigma = max(v["sigma_n_mm2"] for v in good.values())
        new = P.make_param(KEY, kmap, confidence="estimated", sigma=sigma,
                           source=f"spindle load vs known cut ({n} samples, passive)")
        P.apply_update(self.machine_id, {KEY: new}, {"event": "passive spindle-load fit",
                                                      "fit": {k: {f: v[f] for f in ("kc_n_mm2", "n", "confidence")}
                                                              for k, v in good.items()}}, "haas-passive", self.root)
        return True
