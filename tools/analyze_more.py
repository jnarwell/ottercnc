"""Analyses for G3 (gauge_dial), M5b (runlag), M7 (position) and H1 (homing).

M7 and H1 are one run per position / per homing: each run adds itself to a series file in
the runs folder (series-*.jsonl, one line per run, replaced if the same run is re-analysed)
and reports the whole series so far.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from calib import Calibration
from svgplot import Series, plot

if TYPE_CHECKING:
    from executor import TestData

G2_LOOP_N_PER_MM = 74.0  # G2 run 163238: gauge + clamp + pin + machine, force vs commanded travel
FIT_BAND = (0.2, 0.9)  # fraction of the cycle's cap used for the straight-line fits


def _save(td: "TestData", name: str, svg: str) -> str:
    (td.dir / name).write_text(svg)
    return name


def _root(td: "TestData") -> Path:
    r = td.extra.get("root")
    return Path(r) if r else td.dir.parent.parent


def _sign(td: "TestData") -> str:
    t = td.test.touch
    return f"{t.axis}{'+' if t.toward > 0 else '-'}"


def _series_put(path: Path, entry: dict) -> list[dict]:
    """Add (or replace, same run dir) this run's line; return every line."""
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []
    rows = [r for r in rows if r.get("dir") != entry["dir"]] + [entry]
    path.write_text("".join(json.dumps(r, default=float) + "\n" for r in rows))
    return rows


def _reads(td: "TestData", pattern: str) -> list[dict]:
    rx = re.compile(pattern)
    return [r for r in td.rows if r["kind"] == "read" and r["into_div"] is not None and rx.search(r["label"])]


# ---- G3 -----------------------------------------------------------------------------------------------
def _compliance(F: np.ndarray, x: np.ndarray) -> float | None:
    """mm per N: slope of displacement on force (force is the better-known variable)."""
    if len(F) < 3 or np.ptp(F) < 1.0:
        return None
    return float(np.polyfit(F, x, 1)[0])


def _width_um(Fi, xi, Fo, xo, at: float) -> float | None:
    """Out-curve minus in-curve at force `at` (um)."""
    if len(Fi) < 2 or len(Fo) < 2 or not (min(Fi) <= at <= max(Fi) and min(Fo) <= at <= max(Fo)):
        return None
    oi, oo = np.argsort(Fi), np.argsort(Fo)
    return float((np.interp(at, Fo[oo], xo[oo]) - np.interp(at, Fi[oi], xi[oi])) * 1000.0)


def _g3_cycle(td: "TestData", cal: Calibration, name: str, cap: float, free: float) -> dict | None:
    rows = [r for r in td.rows if r["kind"] == "gauge" and r["div"] is not None and r["value"] is not None]
    ins = [r for r in rows if r["label"] == f"{name} in"]
    outs = [r for r in rows if r["label"] == f"{name} out"]
    if len(ins) < 4:
        return None

    def arr(rs):
        F = np.array([r["value"] for r in rs], float) - free
        c = np.array([r["depth_mm"] for r in rs], float)
        div = np.array([r["div"] for r in rs], float)
        return F, c, div
    Fi, ci, divi = arr(ins)
    Fo, co, divo = arr(outs) if outs else (np.array([]), np.array([]), np.array([]))
    sign = 1.0 if np.polyfit(Fi, divi, 1)[0] >= 0 else -1.0 if np.ptp(Fi) > 1 else 1.0
    ref = divi[0]
    di = sign * (divi - ref) * cal.um_per_div / 1000.0
    do = sign * (divo - ref) * cal.um_per_div / 1000.0
    peak = float(Fi.max())
    band = (Fi >= FIT_BAND[0] * peak) & (Fi <= FIT_BAND[1] * peak)
    C_loop, C_side = _compliance(Fi[band], ci[band]), _compliance(Fi[band], di[band])
    out = {"name": name, "cap_N": cap, "peak_N": peak, "points_in": len(ins), "points_out": len(outs),
           "dial_sign": sign}
    if C_loop and C_side is not None:
        C_m = C_loop - C_side
        out.update(loop_N_per_mm=1 / C_loop, side_N_per_mm=1 / C_side if C_side > 0 else None,
                   machine_N_per_mm=1 / C_m if C_m > 0 else None, side_share=C_side / C_loop)
    mid = 0.5 * peak
    out.update(hyst_loop_um=_width_um(Fi, ci, Fo, co, mid), hyst_side_um=_width_um(Fi, di, Fo, do, mid),
               hyst_machine_um=_width_um(Fi, ci - di, Fo, co - do, mid), hyst_at_N=mid)
    if len(do):
        out["dial_unreturned_um"] = float(do[-1] * 1000.0)
    out["_curves"] = (Fi, ci, di, Fo, co, do)
    return out


def _abs(v: float | None) -> float | None:
    return None if v is None else abs(v)


def gauge_dial(td: "TestData", cal: Calibration) -> dict:
    g3 = td.extra.get("g3")
    if not g3:
        return {"headline": "no gauge/dial data (stopped before the gauge read free)", "flags": ["NO_DATA"]}
    free = g3["free_N"]
    cycles = []
    for c in g3["cycles"]:
        r = _g3_cycle(td, cal, c["name"], c["cap_N"], free)
        if r is not None:
            cycles.append({**r, "stop": c["stop"], "contact_mm": c["contact_mm"]})
    if not cycles:
        return {"headline": "too few loaded steps", "flags": ["NO_DATA"]}
    flags = [f"DIAL_GAIN_SETUP: dial um use {cal.um_per_div:.2f} um/div ({cal.gain_source}); the stylus on the "
             "nut sits at another angle than on the pin - a G1 shim on the nut fixes it"]
    for c in cycles:
        if c["stop"] != "cap":
            flags.append(f"STOPPED_EARLY: {c['name']}: {c['stop']}")
        sh = c.get("side_share")
        if sh is not None and not 0.0 < sh < 1.0:
            flags.append(f"SHARE_IMPOSSIBLE: {c['name']}: dial says the gauge side took {sh:.0%} of the travel "
                         "(stylus not on the nut, slipping, or the dial reading the wrong way)")
    c1 = cycles[0]
    Fi, ci, di, Fo, co, do = c1["_curves"]
    p = _save(td, "gauge_dial.svg", plot(
        [Series("commanded (loop)", tuple(ci - ci[0]), tuple(Fi)), Series("dial: spindle (gauge side)", tuple(di), tuple(Fi)),
         Series("commanded - dial (machine)", tuple((ci - ci[0]) - di), tuple(Fi)),
         Series("loop out", tuple(co - ci[0]), tuple(Fo), dots=True)],
        f"{td.test.key}: {c1['name']}", "displacement (mm)", "force above free (N)"))
    for c in cycles:
        c.pop("_curves")

    def fmt(v, unit="", f="{:.0f}"):
        return "n/a" if v is None else f.format(v) + unit
    head = (f"machine {fmt(c1.get('machine_N_per_mm'), ' N/mm')}, gauge+clamp+pin {fmt(c1.get('side_N_per_mm'), ' N/mm')} "
            f"(loop {fmt(c1.get('loop_N_per_mm'), ' N/mm')}; G2 {G2_LOOP_N_PER_MM:g}); gauge side "
            f"{fmt(None if c1.get('side_share') is None else 100 * c1['side_share'], '%')} of the compliance; "
            f"loop width at {c1['hyst_at_N']:.0f} N: gauge side {fmt(_abs(c1['hyst_side_um']), ' um', '{:.1f}')}, "
            f"machine {fmt(_abs(c1['hyst_machine_um']), ' um', '{:.1f}')}")
    return {"headline": head, "metrics": {"free_N": free, "cycles": cycles, "g2_loop_N_per_mm": G2_LOOP_N_PER_MM},
            "flags": flags, "plots": [p]}


# ---- M5b ----------------------------------------------------------------------------------------------
TRIP_RX = re.compile(r"^(pre|return) (\S+) F(\S+) (in|out) w(\S+) #(\d+)$")


def runlag(td: "TestData", cal: Calibration) -> dict:
    pre, ret = {}, {}
    for r in td.rows:
        m = TRIP_RX.match(r["label"]) if r["kind"] == "read" else None
        if m and r["into_div"] is not None:
            key = (float(m.group(2)), float(m.group(3)), m.group(4), float(m.group(5)), int(m.group(6)))
            (pre if m.group(1) == "pre" else ret)[key] = r["into_div"]
    trips = [{"dist": k[0], "feed": k[1], "arrive": k[2], "wait_s": k[3], "rep": k[4],
              "error_um": (ret[k] - pre[k]) * cal.um_per_div} for k in sorted(ret) if k in pre]
    skipped = td.extra.get("skipped", [])
    if not trips:
        return {"headline": "no completed trips" + (f"; {len(skipped)} skipped" if skipped else ""),
                "flags": ["NO_DATA"], "metrics": {"skipped": skipped}}

    def mean(sel) -> float | None:
        v = [x["error_um"] for x in trips if sel(x)]
        return float(np.mean(v)) if v else None
    feeds = sorted({x["feed"] for x in trips})
    table = {f"F{f:g} {a}": {f"{d:g}": mean(lambda x, f=f, a=a, d=d: x["feed"] == f and x["arrive"] == a
                                             and x["dist"] == d and x["wait_s"] == 0)
                             for d in sorted({x["dist"] for x in trips})}
             for f in feeds for a in ("in", "out")}
    nw = [x for x in trips if x["wait_s"] == 0]
    pairs_speed = [(a["error_um"], b["error_um"]) for a in nw for b in nw
                   if a["feed"] == feeds[0] and b["feed"] == feeds[-1] and
                   (a["dist"], a["arrive"], a["rep"]) == (b["dist"], b["arrive"], b["rep"])]
    pairs_arr = [(a["error_um"], b["error_um"]) for a in nw for b in nw if a["arrive"] == "in" and b["arrive"] == "out"
                 and (a["dist"], a["feed"], a["rep"]) == (b["dist"], b["feed"], b["rep"])]
    speed = float(np.mean([b - a for a, b in pairs_speed])) if len(feeds) > 1 and pairs_speed else None
    arrival = float(np.mean([a - b for a, b in pairs_arr])) if pairs_arr else None
    waits = {}
    for x in trips:
        if x["wait_s"] > 0:
            ctl = [y["error_um"] for y in nw if y["dist"] == x["dist"] and y["feed"] == x["feed"] and y["arrive"] == x["arrive"]]
            if ctl:
                waits[f"F{x['feed']:g} w{x['wait_s']:g}s"] = x["error_um"] - float(np.mean(ctl))
    slopes = {}
    for f in feeds:
        sel = [x for x in nw if x["feed"] == f and x["arrive"] == "in"]
        if len({x["dist"] for x in sel}) >= 3:
            slopes[f"F{f:g}"] = float(np.polyfit(np.log10([x["dist"] for x in sel]), [x["error_um"] for x in sel], 1)[0])
    series = []
    for name, row in table.items():
        pts = [(np.log10(float(d)), v) for d, v in row.items() if v is not None]
        if pts:
            series.append(Series(name, tuple(p[0] for p in pts), tuple(p[1] for p in pts), line=True))
    p = _save(td, "runlag.svg", plot(series, f"{td.test.key}: return error after a trip", "log10 distance (mm)",
                                     "um (+ = stopped further into the tip)"))
    lo = table.get(f"F{feeds[0]:g} in", {})
    by_d = ", ".join(f"{d}: {v:+.1f}" for d, v in lo.items() if v is not None)
    head = (f"F{feeds[0]:g} arriving in, by distance (um): {by_d}; "
            + (f"F{feeds[-1]:g} minus F{feeds[0]:g} {speed:+.1f} um; " if speed is not None else "")
            + (f"arriving in minus out {arrival:+.1f} um; " if arrival is not None else "")
            + ("; ".join(f"wait {k} {v:+.1f} um" for k, v in waits.items()) + "; " if waits else "")
            + (f"skipped {len(skipped)} trips that did not fit ({', '.join(s['trip'] for s in skipped[:4])}"
               f"{'...' if len(skipped) > 4 else ''})" if skipped else "no trips skipped"))
    flags = [f"SKIPPED_TRIPS: {len(skipped)} did not fit the travel available"] if skipped else []
    return {"headline": head, "metrics": {"trips": trips, "table_um": table, "speed_effect_um": speed,
                                          "arrival_effect_um": arrival, "wait_effect_um": waits,
                                          "slope_um_per_decade": slopes, "skipped": skipped},
            "flags": flags, "plots": [p]}


# ---- M7 -----------------------------------------------------------------------------------------------
def position(td: "TestData", cal: Calibration) -> dict:
    rep = np.array([r["into_div"] for r in _reads(td, r"^P0 \d+$")]) * cal.um_per_div
    a = np.array([r["into_div"] for r in _reads(td, "^arrive-in")]) * cal.um_per_div
    b = np.array([r["into_div"] for r in _reads(td, "^arrive-out")]) * cal.um_per_div
    if len(rep) < 3 or len(a) < 2 or len(b) < 2 or not td.touches:
        return {"headline": "too few readings", "flags": ["NO_DATA"]}
    t = td.test.touch
    tc = td.touches[0]
    r0 = next(r for r in td.rows if r["kind"] == "touch")
    here = {"X": r0["mpos_x"], "Y": r0["mpos_y"], "Z": r0["mpos_z"]}
    entry = {"dir": f"{td.dir.parent.name}/{td.dir.name}", "t": r0["t"], "axis": t.axis,
             "pos_mm": tc["p0_mpos"], "mpos": here, "homed": bool(td.extra.get("homed")),
             "sigma_um": float(np.std(rep, ddof=1)), "lost_motion_um": float(np.mean(a) - np.mean(b)),
             "sigma_in_um": float(np.std(a, ddof=1)), "sigma_out_um": float(np.std(b, ddof=1))}
    rows = _series_put(_root(td) / f"series-m7-{_sign(td)}.jsonl", entry)
    rows = sorted(rows, key=lambda r: r["pos_mm"] if r["pos_mm"] is not None else 0)
    xs = tuple(r["pos_mm"] for r in rows)
    p = _save(td, "position.svg", plot(
        [Series("lost motion", xs, tuple(r["lost_motion_um"] for r in rows), line=True),
         Series("repeatability 1-sigma", xs, tuple(r["sigma_um"] for r in rows), line=True)],
        f"{td.test.key}: along {t.axis}", f"{t.axis} machine position at P0 (mm)", "um"))
    flags = [] if entry["homed"] else ["NOT_HOMED: positions are from wherever the controller started; home "
                                       "before each run so positions compare"]
    tab = "; ".join(f"{t.axis}{r['pos_mm']:.0f}: lost {r['lost_motion_um']:+.1f}, sigma {r['sigma_um']:.1f}" for r in rows)
    return {"headline": f"here ({t.axis} {entry['pos_mm']:.1f}): lost motion {entry['lost_motion_um']:+.1f} um, "
                        f"repeatability {entry['sigma_um']:.1f} um; all positions: {tab}",
            "metrics": {**entry, "series": rows}, "flags": flags, "plots": [p]}


# ---- H1 -----------------------------------------------------------------------------------------------
def surface_mm(touch: dict, toward: int, um_per_div: float) -> float:
    """Where the indicator's free surface is, in machine coordinates along the axis: P0 plus the
    tip's deflection measured by the dial (so not limited to whole motor steps)."""
    defl = abs(touch["p0_div"] - touch["free_div"]) * um_per_div / 1000.0
    return touch["p0_mpos"] - toward * defl


def homing(td: "TestData", cal: Calibration) -> dict:
    t = td.test.touch
    start = td.extra.get("h1_start")
    if not td.touches or start is None:
        return {"headline": "no touch-off / no homing reference", "flags": ["NO_DATA"]}
    tc = td.touches[0]
    reads = [r["into_div"] for r in _reads(td, r"^P0 \d+$")]
    entry = {"dir": f"{td.dir.parent.name}/{td.dir.name}", "series": start["series"], "test": td.test.key,
             "t": tc["t"], "surface_mm": surface_mm(tc, t.toward, cal.um_per_div), "p0_mpos": tc["p0_mpos"],
             "contact_mpos": tc["contact_mpos"], "repeat_um": float(np.ptp(reads) * cal.um_per_div) if len(reads) > 1 else None,
             "goto_to": td.extra.get("goto_to"), "homed": bool(td.extra.get("homed"))}
    rows = [r for r in _series_put(_root(td) / f"series-h1-{_sign(td)}.jsonl", entry) if r["series"] == start["series"]]
    ref = next((r for r in rows if r["dir"] == start["series"]), None)
    if ref is None:
        return {"headline": "reference run missing from the series file", "flags": ["NO_DATA"], "metrics": entry}
    rep = [r for r in rows if r["dir"] != ref["dir"]]
    err = [(r["surface_mm"] - ref["surface_mm"]) * 1000.0 for r in rep]
    xs = tuple(range(1, len(err) + 1))
    plots = []
    if err:
        plots.append(_save(td, "homing.svg", plot([Series("indicator surface vs reference", xs, tuple(err), line=True)],
                                                  f"{td.test.key}: after each homing", "homing #", "um (machine coords)")))
    if td.test.key.startswith("H1a"):
        head = (f"reference: indicator surface at {t.axis} {entry['surface_mm']:.4f} mm (machine); start point "
                f"{start['start_mpos']} stored. Now press Home and run H1 repeat, x5")
    else:
        head = (f"this homing: surface {err[-1]:+.1f} um from the reference along {t.axis}; over {len(err)} homings "
                f"mean {np.mean(err):+.1f}, range {np.ptp(err):.1f}"
                + (f", 1-sigma {np.std(err, ddof=1):.1f} um" if len(err) > 1 else " um"))
    flags = ["AXIS_ONLY: the dial sees homing error along this axis only; X/Z (or Y) need their own setup"]
    if any(r["repeat_um"] is not None and r["repeat_um"] > 5 for r in rows):
        flags.append("TOUCH_SCATTER: two readings in one cycle differ by more than 5 um")
    return {"headline": head, "metrics": {**entry, "errors_um": err, "reference": ref, "series_runs": len(rows)},
            "flags": flags, "plots": plots}


ROUTINES = {"gauge_dial": gauge_dial, "runlag": runlag, "position": position, "homing": homing}
