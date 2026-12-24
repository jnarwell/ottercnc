"""Recording -> profile values. One function per catalog analysis id.

Each takes (result, ctx) and returns proposals, never writes anything:

  result  what the run produced. Suite tests: {"run_dir": path} (the executor's per-test folders,
          each with summary.json from analyze.py / analyze_more.py) or {"summaries": {key: summary}}.
          Other tests document their own shape below.
  ctx     {"profile": current profile, "source": file/run/test id, "date": YYYY-MM-DD, "sim": bool, ...}
  ->      [{"key", "value", "sigma", "confidence", "source", "date", "note"}]

The numbers come from the existing analyses (analyze.reversal, analyze.stiffness, analyze.block,
analyze_more.gauge_dial, gaugetest summaries, soundsuite spindle/tap, serial_stats); this module
only picks the right metric, applies the dial gain when one is known, and states confidence.
"""
from __future__ import annotations

import json
import statistics as st
from pathlib import Path

import numpy as np

NOMINAL_UM_PER_DIV = 12.7
MERGE_FRAC = 0.02  # two mode frequencies within 2 % are one line


class NoData(ValueError):
    """The recording does not hold what this analysis needs."""


def _py(v):
    """Plain JSON types (numpy scalars/arrays become floats/lists)."""
    if isinstance(v, dict):
        return {str(k): _py(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, np.ndarray)):
        return [_py(x) for x in v]
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.floating):
        return float(v)
    return v


def _prop(key: str, value, ctx: dict, *, sigma=None, confidence: str = "measured", note: str = "") -> dict:
    return {"key": key, "value": _py(value), "sigma": None if sigma is None else round(float(sigma), 6),
            "confidence": confidence, "source": ctx.get("source") or ctx.get("test_id", "learn"),
            "date": ctx.get("date"), "note": note}


def _param(ctx: dict, key: str):
    p = (ctx.get("profile") or {}).get("params", {}).get(key)
    return None if p is None else p.get("value")


# ---- reading executor output --------------------------------------------------------------------
def load_summaries(run_dir: str | Path) -> dict[str, dict]:
    """{test key: summary} from an executor suite folder (NN-KEY/summary.json)."""
    out = {}
    for f in sorted(Path(run_dir).glob("*/summary.json")):
        name = f.parent.name
        key = name.split("-", 1)[1] if name[:2].isdigit() and "-" in name else name
        try:
            out[key] = json.loads(f.read_text())
        except json.JSONDecodeError as exc:
            raise NoData(f"{f}: not JSON ({exc})") from exc
    return out


def _summaries(result: dict) -> dict[str, dict]:
    if "summaries" in result:
        return dict(result["summaries"])
    if "run_dir" in result:
        return load_summaries(result["run_dir"])
    raise NoData("need 'summaries' or 'run_dir'")


def _find(summ: dict[str, dict], prefix: str, axis_tag: str = "") -> tuple[str, dict]:
    # the X suites name their tests by the dial's side (M2-reversal-X+, suites.suites("X+")): the tag
    # matches with or without it
    hits = [(k, v) for k, v in summ.items() if k.startswith(prefix)
            and (not axis_tag or k.endswith(axis_tag) or k[:-1].endswith(axis_tag) and k[-1] in "+-")]
    if not hits:
        raise NoData(f"no {prefix}{'*' + axis_tag if axis_tag else ''} summary in the recording")
    return hits[-1]


def _gain_factor(summ: dict[str, dict]) -> tuple[float, str]:
    """um at nominal gain x factor = real um, from a G1 shim summary when one passed."""
    for k, s in summ.items():
        if k.startswith("G1-gain-shim"):
            cal = s.get("calibration") or {}
            if cal.get("um_per_div"):
                return float(cal["um_per_div"]) / NOMINAL_UM_PER_DIV, f"gain from {k} ({cal['um_per_div']} um/div)"
    return 1.0, "dial at nominal 12.7 um/div (no G1 shim in this run)"


# ---- controller ---------------------------------------------------------------------------------
GRBL = {100: "steps_per_mm_x", 101: "steps_per_mm_y", 102: "steps_per_mm_z", 110: "max_rate_x_mm_min",
        111: "max_rate_y_mm_min", 112: "max_rate_z_mm_min", 120: "accel_x_mm_s2", 121: "accel_y_mm_s2",
        122: "accel_z_mm_s2", 130: "travel_x_mm", 131: "travel_y_mm", 132: "travel_z_mm"}


def parse_grbl_settings(text: str) -> dict[int, float]:
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("$") and "=" in line:
            k, v = line[1:].split("=", 1)
            try:
                out[int(k)] = float(v.split()[0])
            except (ValueError, IndexError):
                continue
    return out


def controller_settings(result: dict, ctx: dict) -> list[dict]:
    """result: {"text": "$$ reply"} or {"settings": {100: 40.0, ...}} (Grbl numbering)."""
    s = ({int(k): float(v) for k, v in result["settings"].items()} if "settings" in result
         else parse_grbl_settings(result.get("text", "")))
    if not any(n in s for n in GRBL):
        raise NoData("no Grbl $100-$132 settings in the reply")
    out = []
    for n, key in GRBL.items():
        if n not in s:
            continue
        if key.startswith("steps"):
            out.append(_prop(key, s[n], ctx, confidence="estimated",
                             note="configured value; the scale test proves a commanded mm is a real mm"))
        elif key.startswith("travel"):
            out.append(_prop(key, s[n], ctx, confidence="estimated",
                             note=f"${n} is the homing search span, not the real travel; the travel test measures it"))
        else:
            out.append(_prop(key, s[n], ctx, sigma=0.0, note=f"${n}: the controller enforces this"))
    return out


def motion_timing(result: dict, ctx: dict) -> list[dict]:
    """result: serial_stats.analyse() output {"moves": [{axis, dist, feed, planned_s, seen_s}]}
    or {"serial_log": path}. Moves that take the planned trapezoid (+ poll latency) confirm the
    declared accel and max rate; moves that take longer say the machine cannot follow them."""
    if "serial_log" in result:
        import serial_stats
        result = serial_stats.analyse(str(result["serial_log"]), result.get("t0"), result.get("t1"))
    moves = result.get("moves") or []
    out = []
    for a in "xyz":
        mv = [m for m in moves if m["axis"].lower() == a and m["planned_s"] >= 0.3]
        if len(mv) < 3:
            continue
        lag = [m["seen_s"] - m["planned_s"] for m in mv]
        med, spread = st.median(lag), (max(lag) - min(lag))
        follows = -0.05 <= med <= 0.15
        for key in (f"accel_{a}_mm_s2", f"max_rate_{a}_mm_min"):
            v = _param(ctx, key)
            if v is None:
                continue
            out.append(_prop(key, v, ctx, confidence="measured" if follows else "estimated",
                             note=f"{len(mv)} {a.upper()} moves: seen - planned median {med * 1000:.0f} ms "
                                  f"(spread {spread * 1000:.0f} ms) -> "
                                  + ("machine follows the planned trapezoid" if follows else
                                     "moves run long: lower accel/max rate or check for stalls")))
    if not out:
        raise NoData("fewer than 3 timed moves of 0.3 s or longer on any axis")
    return out


def travel(result: dict, ctx: dict) -> list[dict]:
    """result: {"axes": {"x": {check, reached_mpos, set_mm}}} from the travel check (learn.catalog
    TRAVEL_VERIFY: each axis driven to 10 mm short of its configured end, the person says how it went),
    or the older {"ends": {"x": [mpos at one end, mpos at the other], ...}} jogged by the operator.
    Machine coordinates: home is 0, the configured end is -travel."""
    if result.get("axes"):
        return _travel_checked(result["axes"], ctx)
    out = []
    for a, (p, q) in (result.get("ends") or {}).items():
        out.append(_prop(f"travel_{a.lower()}_mm", round(abs(float(q) - float(p)), 3), ctx, sigma=0.5,
                         note="jogged end to end after homing; +-0.5 mm for where the operator stopped"))
    if not out:
        raise NoData("need 'ends' per axis")
    return out


def _travel_checked(axes: dict, ctx: dict) -> list[dict]:
    from learn.catalog import TRAVEL_VERIFY
    from service import END_MARGIN_MM
    short, out, why = TRAVEL_VERIFY["short_mm"], [], []
    on = f"verified {ctx['date']}" if ctx.get("date") else "verified"
    for a, r in axes.items():
        key, A = f"travel_{a.lower()}_mm", a.upper()
        cp = (ctx.get("profile") or {}).get("params", {}).get(key) or {}
        conf = cp.get("value") if cp.get("confidence") != "default" else None  # a typical value is not configured
        reach = round(abs(float(r["reached_mpos"])), 3)
        if r["check"] == "touched":
            if r.get("set_mm") is None:
                why.append(f"{A} touched or nearly did {reach:g} mm from home; its travel was left as it was")
                continue
            out.append(_prop(key, round(float(r["set_mm"]), 3), ctx, note=(
                f"touched or nearly did {reach:g} mm from home; set "
                f"{reach - float(r['set_mm']):g} mm short of that, as the person confirmed")))
            continue
        if conf is None:
            why.append(f"{A}: no configured travel to check against: read the controller's settings first")
            continue
        if r["check"] == "clear":
            if reach < conf - short - 0.5:  # it never got near the configured end: nothing is verified
                why.append(f"{A} got only {reach:g} mm of the configured {conf:g} mm (OtterCNC's own limit is shorter)")
                continue
            out.append(_prop(key, conf, ctx, note=f"{on}: driven to {short:g} mm short of the configured end, "
                             "clear of everything (travel check)"))
        else:  # "more": stepped on toward the hard stop
            if reach >= conf - END_MARGIN_MM - 0.5:  # stepped to OtterCNC's limit: more room than configured
                out.append(_prop(key, conf, ctx, note=f"{on}: more room than configured; stepped to {reach:g} mm, "
                                 "OtterCNC's limit"))
            else:
                out.append(_prop(key, reach, ctx, sigma=0.5,
                                 note="stepped to just short of the hard stop after homing; +-0.5 mm for where the person stopped"))
    if not out:
        raise NoData("; ".join(why) or "no axis checked")
    return out


# ---- dial tests ---------------------------------------------------------------------------------
def _axis_tag(axis: str) -> str:
    return "" if axis == "y" else "-X"


def lost_motion(axis: str):
    def run(result: dict, ctx: dict) -> list[dict]:
        summ = _summaries(result)
        key, s = _find(summ, "M2-reversal", _axis_tag(axis) if axis != "y" else "")
        if axis == "y" and "-X" in key:
            raise NoData("only X reversal summaries in this recording")
        m = s.get("metrics") or {}
        if "lost_motion_um" not in m:
            raise NoData(f"{key}: {s.get('headline', 'no lost_motion_um')}")
        g, gnote = _gain_factor(summ)
        lm = abs(float(m["lost_motion_um"])) * g
        n_in, n_out = len(m.get("in_um") or [1, 1]), len(m.get("out_um") or [1, 1])
        sig = float(np.hypot(m.get("sigma_in_um", 0.0) / np.sqrt(n_in), m.get("sigma_out_um", 0.0) / np.sqrt(n_out))) * g
        return [_prop(f"lost_motion_{axis}_um", round(lm, 2), ctx, sigma=sig, note=f"{key}; {gnote}")]
    return run


def scale(axis: str):
    def run(result: dict, ctx: dict) -> list[dict]:
        summ = _summaries(result)
        key, s = _find(summ, "S1-block-scale", "" if axis == "y" else "-X")
        m = s.get("metrics") or {}
        if "controller_mm" not in m:
            raise NoData(f"{key}: {s.get('headline', 'no block metrics')}")
        steps = _param(ctx, f"steps_per_mm_{axis}") or 40.0
        true = steps * float(m["controller_mm"]) / float(m["block_mm"])
        rep = max(m.get("touch_repeat_um") or [1.0]) / 1000.0
        sig = steps * rep / float(m["block_mm"])
        return [_prop(f"steps_per_mm_{axis}", round(true, 4), ctx, sigma=sig,
                      note=f"{key}: {m['error_um']:+.1f} um over {m['block_mm']:.1f} mm ({m.get('ppm', 0):+.0f} ppm); "
                           "block taken as nominal")]
    return run


def stiffness(axis: str):
    """G2 gaugetest summary {"cycles": [{name, stiffness_N_per_um}]} (machine + gauge + clamp in
    series: a lower bound), or a G3 gauge_dial summary (metrics.cycles[].machine_N_per_mm: the
    machine alone)."""
    def run(result: dict, ctx: dict) -> list[dict]:
        if "summary" in result or "summaries" in result or "run_dir" in result:
            summ = {"G2": result["summary"]} if "summary" in result else _summaries(result)
        else:
            raise NoData("need 'summary' (gaugetest) or 'summaries'/'run_dir'")
        for k, s in summ.items():
            cyc = (s.get("metrics") or {}).get("cycles") if k.startswith("G3") else None
            if cyc:
                vals = [c["machine_N_per_mm"] for c in cyc if c.get("machine_N_per_mm") and c["name"] != "half load"]
                if vals:
                    return [_prop(f"stiffness_{axis}_n_per_mm", round(st.mean(vals), 1), ctx,
                                  sigma=st.stdev(vals) if len(vals) > 1 else None,
                                  note=f"{k}: machine alone (dial on the spindle nut), {len(vals)} cycles")]
        for k, s in summ.items():
            cyc = [c for c in s.get("cycles") or [] if c.get("stiffness_N_per_um") and c.get("name") != "half load"
                   and not str(c.get("name", "")).startswith("coarse")]
            if len(cyc) > 1:
                cyc = cyc[1:]  # the first load seats the gauge (163238: 25 um permanent set)
            if cyc:
                vals = [c["stiffness_N_per_um"] * 1000.0 for c in cyc]
                return [_prop(f"stiffness_{axis}_n_per_mm", round(st.mean(vals), 1), ctx,
                              sigma=st.stdev(vals) if len(vals) > 1 else None,
                              note=f"{k}: machine + gauge + clamp in series ({len(vals)} settled cycles); "
                                   "the machine alone is at least this stiff")]
        raise NoData("no stiffness cycles in the recording")
    return run


def deflection_tool(result: dict, ctx: dict) -> list[dict]:
    """Hand-force test at the bit (analyze.stiffness): um per N at the tool -> mm per N."""
    summ = _summaries(result)
    key, s = _find(summ, "F1")
    m = s.get("metrics") or {}
    if not m.get("um_per_N"):
        raise NoData(f"{key}: {s.get('headline', 'no um_per_N')}")
    pts = m.get("points") or []
    sig = None
    if len(pts) >= 3:
        F, D = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
        res = D - np.polyval(np.polyfit(F, D, 1), F)
        sig = float(np.sqrt(np.sum(res ** 2) / max(1, len(F) - 2) / np.sum((F - F.mean()) ** 2))) / 1000.0
    g, gnote = _gain_factor(summ)
    total = abs(float(m["um_per_N"])) * g / 1000.0        # mm/N at the bit: machine + tool
    kx = (((ctx.get("profile") or {}).get("params") or {}).get("stiffness_x_n_per_mm") or {}).get("value")
    bend = max(0.0, total - 1.0 / kx) if kx else total     # the intent model adds machine compliance itself
    return [_prop("deflection_tool_mm_per_n", {str(ctx.get("tool", "*")): round(bend, 6)}, ctx, sigma=sig,
                  note=f"{key}: force by hand at the bit near its tip, minus 1/k_x; {gnote}")]


# ---- sound --------------------------------------------------------------------------------------
def _segments(result: dict, prefix: str) -> list[dict]:
    if "segments" in result:
        return list(result["segments"])
    summ = _summaries(result)
    _, s = _find(summ, prefix)
    return list(s.get("segments") or [])


def spindle(result: dict, ctx: dict) -> list[dict]:
    """S1 sound summary: segments with 'dial' and 'rpm' (soundsuite.spindle_segment)."""
    seg = [r for r in _segments(result, "S1-spindle") if r.get("rpm") and r.get("dial") is not None]
    if not seg:
        raise NoData("no spindle speed heard at any dial")
    rpm = {str(r["dial"]): float(r["rpm"]) for r in seg}
    spreads = [r["rpm_spread"] / 2 for r in seg if r.get("rpm_spread")]  # half the agreeing range
    clipped = [str(r["dial"]) for r in seg if (r.get("peak") or 0) >= 0.999]
    note = f"{len(rpm)} dials from the tooth-pass tone (no rpm hint)"
    if clipped:
        note += f"; mic clipped at dial {', '.join(clipped)} (frequency survives clipping, levels do not)"
    return [_prop("spindle_dial_rpm", rpm, ctx,
                  sigma=round(st.median(spreads), 0) if spreads else None, note=note + "; sigma = median half-range")]


def merge_lines(freqs: list[float], tol: float = MERGE_FRAC) -> list[float]:
    out: list[list[float]] = []
    for f in sorted(freqs):
        if out and abs(f - st.mean(out[-1])) <= tol * f:
            out[-1].append(f)
        else:
            out.append([f])
    return [round(st.mean(g), 1) for g in out]


def tap(result: dict, ctx: dict, max_lines: int = 3) -> list[dict]:
    """S2 tap summary: modes per segment (soundsuite.tap_segment). Keeps modes above the lowest
    tooth-pass frequency (below it regeneration is weak: edge/EDGE.md), seen in at least 3 taps,
    merged across bit and body, strongest-by-hits first."""
    seg = [r for r in _segments(result, "S2-tap") if r.get("modes")]
    if not seg:
        raise NoData("no tap modes found")
    rpm = _param(ctx, "spindle_dial_rpm") or {}
    flutes = _param(ctx, "spindle_flutes_default") or 2
    floor_hz = min(rpm.values()) * flutes / 60.0 if rpm else 0.0
    cand = [(m["hz"], m["seen_in"]) for r in seg for m in r["modes"] if m["seen_in"] >= 3 and m["hz"] >= floor_hz]
    if not cand:
        raise NoData("no mode seen in 3 or more taps above tooth pass")
    lines = merge_lines([f for f, _ in cand])
    hits = {l: sum(n for f, n in cand if abs(f - l) <= MERGE_FRAC * l) for l in lines}
    top = sorted(sorted(lines, key=lambda l: -hits[l])[:max_lines])
    clipped = any((r.get("peak") or 0) >= 0.999 for r in seg)
    return [_prop("chatter_lines_hz", top, ctx, sigma=None,
                  note=f"tap modes above {floor_hz:.0f} Hz tooth pass, hits {[hits[l] for l in top]}"
                       + ("; taps clipped the mic (frequencies valid)" if clipped else ""))]


# ---- cutting ------------------------------------------------------------------------------------
def fit_cut_k(rows: list[dict], *, k_side: float, feed: float, flutes: int, depth: float, ramp_len: float,
              rpm_by_slot: dict, sag_by_slot: dict | None = None) -> tuple[float, float, int]:
    """Side force vs chip, through the origin: offset * k = K * depth * f_z (2026-12-19/deflection_fit.py).
    rows: [{slot, offset_mm, late_start_mm}] -> (K N/mm^2, residual rms N, n)."""
    x, y = [], []
    for r in rows:
        s = int(r["slot"])
        if s not in rpm_by_slot or r.get("offset_mm") in (None, ""):
            continue
        late = float(r.get("late_start_mm") or 0.0)
        d = depth - late * depth / ramp_len
        fz = feed / (float(rpm_by_slot[s]) * (1 - (sag_by_slot or {}).get(s, 0.0)) * flutes)
        x.append(d * fz)
        y.append(float(r["offset_mm"]) * k_side)
    if len(x) < 3:
        raise NoData(f"need 3+ measured slots (wander), have {len(x)}")
    xa, ya = np.array(x), np.array(y)
    K = float(xa @ ya / (xa @ xa))
    return K, float(np.sqrt(np.mean((ya - K * xa) ** 2))), len(x)


def _cut_line(sound: list[dict]) -> float | None:
    hz = [r["onset_hz"] for r in sound if r.get("onset_hz")]
    if len(hz) < 3:
        return None
    med = st.median(hz)
    near = [h for h in hz if abs(h - med) <= 0.05 * med]
    return round(st.median(near), 0) if len(near) >= 3 else None


def cutting_ladder(material: str, tool: str, axis: str = "x"):
    """result: {"sound": [{slot, dial, rpm_air, onset_hz}], "wander": [{slot, offset_mm,
    late_start_mm}], "feed", "flutes", "depth", "ramp_len"} (chatter-map / steel-ladder)."""
    def run(result: dict, ctx: dict) -> list[dict]:
        sound = list(result.get("sound") or [])
        out = []
        line = _cut_line(sound)
        if line is not None:
            old = list(_param(ctx, "chatter_lines_hz") or [])
            out.append(_prop("chatter_lines_hz", merge_lines(old + [line]), ctx,
                             note=f"cut line ~{line:.0f} Hz from {sum(1 for r in sound if r.get('onset_hz'))} "
                                  "unstable slots (non-harmonic, vs measured rpm), added to the tap lines"))
        k_side = _param(ctx, f"stiffness_{axis}_n_per_mm")
        wander = list(result.get("wander") or [])
        if wander and k_side:
            K, rms, n = fit_cut_k(wander, k_side=k_side, feed=float(result["feed"]), flutes=int(result["flutes"]),
                                  depth=float(result["depth"]), ramp_len=float(result["ramp_len"]),
                                  rpm_by_slot={int(r["slot"]): r["rpm_air"] for r in sound},
                                  sag_by_slot=result.get("sag_by_slot"))
            kmap = dict(_param(ctx, "cut_force_k_n_per_mm2") or {})
            kmap[f"{material}|{tool}"] = round(K, 0)
            out.append(_prop("cut_force_k_n_per_mm2", kmap, ctx, sigma=None,
                             note=f"{material}|{tool}: K {K:.0f} N/mm^2 from {n} slots' wander, residual {rms:.2f} N, "
                                  f"k_{axis} {k_side} N/mm"))
        if not out:
            raise NoData("no repeatable cut line and no wander measurements yet")
        return out
    return run


def blind_matrix(result: dict, ctx: dict) -> list[dict]:
    """result: {"cells": [{comp_um, x_mm, y_mm}]} - slot widths read blind (pins/calipers).
    D = X - Y is linear in the X compensation; it crosses zero where comp = lost motion."""
    cells = list(result.get("cells") or [])
    if len(cells) < 4 or len({c["comp_um"] for c in cells}) < 2:
        raise NoData("need 4+ cells at 2+ compensation levels")
    c = np.array([float(x["comp_um"]) / 1000.0 for x in cells])
    d = np.array([float(x["x_mm"]) - float(x["y_mm"]) for x in cells])
    A = np.vstack([np.ones_like(c), c]).T
    (a, b), res, *_ = np.linalg.lstsq(A, d, rcond=None)
    if abs(b) < 0.3:
        raise NoData(f"width barely follows compensation (slope {b:.2f}): not pure play")
    n = len(c)
    s2 = float(np.sum((d - (a + b * c)) ** 2)) / max(1, n - 2)
    cov = s2 * np.linalg.inv(A.T @ A)
    lm = -a / b
    # delta method for -a/b
    g = np.array([-1 / b, a / b ** 2])
    sig = float(np.sqrt(g @ cov @ g))
    return [_prop("lost_motion_x_um", round(lm * 1000.0, 1), ctx, sigma=round(sig * 1000.0, 1),
                  note=f"{n} cells: X - Y = {a:+.3f} + {b:.2f} x comp_mm; zero at {lm * 1000:.0f} um "
                       "(cells cut in pairs: sigma optimistic by up to ~1.4x)")]


# ---- prior-art Learn tests (docs/prior-art/sender-failures.md "Learn"; linuxcnc P-L1) -------------
def _nums(result: dict, key: str, n_min: int = 1) -> list[float]:
    v = result.get(key)
    if not isinstance(v, (list, tuple)) or len(v) < n_min or not all(isinstance(x, (int, float)) for x in v):
        raise NoData(f"{key}: need at least {n_min} numbers")
    return [float(x) for x in v]


def _num_in(result: dict, key: str) -> float:
    v = result.get(key)
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not v == v:
        raise NoData(f"{key}: a measured number is needed")
    return float(v)


def xy_squareness(result: dict, ctx: dict) -> list[dict]:
    """result: {"x_leg_mm", "y_leg_mm", "diag_mm"} measured on the three marks (prior_art.calib)."""
    from prior_art import calib
    try:
        s = calib.squareness(_num_in(result, "x_leg_mm"), _num_in(result, "y_leg_mm"), _num_in(result, "diag_mm"))
    except ValueError as exc:
        raise NoData(str(exc)) from exc
    return [_prop("squareness_xy_deg", round(s["error_deg"], 5), ctx,
                  note=f"diagonal {s['diagonal_error_mm']:+.3f} mm; Y leg end shifted "
                       f"{s['shift_mm_over_y_leg']:+.3f} mm")]


def scale_long(result: dict, ctx: dict) -> list[dict]:
    """result: {"axis": "x"|"y", "commanded_mm", "measured_mm"} (rule between two marks)."""
    from prior_art import calib
    axis = str(result.get("axis", "x")).lower()
    if axis not in ("x", "y"):
        raise NoData("axis must be x or y")
    steps = _param(ctx, f"steps_per_mm_{axis}") or 40.0
    try:
        s = calib.scale_steps(steps, _num_in(result, "commanded_mm"), _num_in(result, "measured_mm"))
    except ValueError as exc:
        raise NoData(str(exc)) from exc
    return [_prop(f"steps_per_mm_{axis}", round(s["new_steps_per_mm"], 4), ctx,
                  note=f"{s['error_pct']:+.3f} % over {result['commanded_mm']:g} mm (rule read to 0.25 mm)")]


def surface_map(result: dict, ctx: dict) -> list[dict]:
    """result: {"map": HeightMap JSON (machine mm)}: plane fit -> tilt and what only a map fixes."""
    import json as _json
    from prior_art import heightmap
    if not isinstance(result.get("map"), dict):
        raise NoData("map: a height map is needed")
    try:
        pl = heightmap.HeightMap.from_json(_json.dumps(result["map"])).plane()
    except heightmap.HeightMapError as exc:
        raise NoData(str(exc)) from exc
    return [_prop("surface_tilt_mm_per_m", round(pl["tilt_mm_per_m"], 4), ctx,
                  note=f"range {pl['range_mm']:.3f} mm"),
            _prop("surface_residual_mm", round(pl["residual_range_mm"], 4), ctx,
                  note="after the plane: a re-zero cannot fix this, a height map can")]


def probe_repeatability(result: dict, ctx: dict) -> list[dict]:
    """result: {"plate_z": [machine Z of each touch on the plate], "stock_z": [optional, the same
    spot without the plate, by paper]}: spread = repeatability; difference = plate as seen."""
    zs = _nums(result, "plate_z", 3)
    out = [_prop("probe_repeat_um", round((max(zs) - min(zs)) * 1000.0, 1), ctx, sigma=st.stdev(zs) * 1000.0,
                 note=f"{len(zs)} touches")]
    if result.get("stock_z"):
        sz = _nums(result, "stock_z", 1)
        out.append(_prop("probe_plate_mm", round(st.fmean(zs) - st.fmean(sz), 4), ctx,
                         note="plate thickness as the machine sees it (touch on plate - touch on stock)"))
    return out


def tool_length_sensor(result: dict, ctx: dict) -> list[dict]:
    """result: {"ref_z": [tool A touches], "new_z": [tool B touches], "length_diff_mm": calipered
    B - A}: repeatability, and the offset's sign checked against the calipers."""
    a, b = _nums(result, "ref_z", 2), _nums(result, "new_z", 2)
    diff = _num_in(result, "length_diff_mm")
    off = st.fmean(b) - st.fmean(a)
    if abs(diff) > 0.5 and off * diff < 0:
        raise NoData(f"sensor offset {off:+.3f} mm has the opposite sign of the calipered {diff:+.3f} mm: "
                     "wrong sign convention, do not use")
    spread = max(max(a) - min(a), max(b) - min(b)) * 1000.0
    return [_prop("tool_sensor_repeat_um", round(spread, 1), ctx,
                  note=f"offset {off:+.3f} mm vs calipers {diff:+.3f} mm")]


def spindle_tram(result: dict, ctx: dict) -> list[dict]:
    """result: {"radius_mm", "x0", "x180", "y90", "y270"}: dial readings (mm) swept on a tram arm.
    Tilt = difference across the circle / diameter."""
    r = _num_in(result, "radius_mm")
    if r <= 0:
        raise NoData("radius_mm must be > 0")
    tx = (_num_in(result, "x180") - _num_in(result, "x0")) / (2 * r) * 1000.0
    ty = (_num_in(result, "y270") - _num_in(result, "y90")) / (2 * r) * 1000.0
    return [_prop("spindle_tram_x_mm_per_m", round(tx, 4), ctx), _prop("spindle_tram_y_mm_per_m", round(ty, 4), ctx)]


def surfacing_pass(result: dict, ctx: dict) -> list[dict]:
    """result: {"heights_mm": [...]} read over the faced spoilboard (dial or calipers)."""
    zs = _nums(result, "heights_mm", 3)
    return [_prop("spoilboard_flatness_mm", round(max(zs) - min(zs), 4), ctx, note=f"{len(zs)} points")]


def axis_error_map_x(result: dict, ctx: dict) -> list[dict]:
    """result: {"readings": [[target, direction, actual, run], ...]} (axiscomp.mapping, ISO 230-2
    style). Linear pitch error (um/m), lost motion (mean reversal) and what is left after both."""
    from axiscomp import mapping
    rows = result.get("readings")
    if not isinstance(rows, list) or len(rows) < 8:
        raise NoData("readings: at least two targets, both directions")
    try:
        s = mapping.summarize([mapping.Reading(float(t), int(d), float(a), int(r)) for t, d, a, r in rows])
    except (TypeError, ValueError) as exc:
        raise NoData(str(exc)) from exc
    xs = np.array([t for t, _, _ in s["rows"]])
    mean = np.array([(u + d) / 2 for _, u, d in s["rows"]])
    slope, icpt = np.polyfit(xs, mean, 1) if len(xs) > 1 else (0.0, float(mean[0]))
    resid = mean - (slope * xs + icpt)
    rep = max(s["repeatability"].values()) * 1000.0
    return [_prop("pitch_error_x_um_per_m", round(float(slope) * 1e6, 2), ctx, sigma=rep),
            _prop("lost_motion_x_um", round(abs(s["mean_reversal"]) * 1000.0, 2), ctx, sigma=rep,
                  note="mean reversal over the travel (cross-checks lost-motion-x)"),
            _prop("periodic_error_x_um", round(float(resid.max() - resid.min()) / 2 * 1000.0, 2), ctx, sigma=rep,
                  note="half the range left after pitch and lost motion")]


ANALYSES = {
    "controller_settings": controller_settings,
    "motion_timing": motion_timing,
    "travel": travel,
    "lost_motion_x": lost_motion("x"),
    "lost_motion_y": lost_motion("y"),
    "scale_x": scale("x"),
    "scale_y": scale("y"),
    "stiffness_x": stiffness("x"),
    "stiffness_y": stiffness("y"),
    "deflection_tool": deflection_tool,
    "spindle": spindle,
    "tap": tap,
    "chatter_map": cutting_ladder("6061", "201"),
    "steel_ladder": cutting_ladder("1018", "201"),
    "blind_matrix": blind_matrix,
    "xy_squareness": xy_squareness,
    "scale_long": scale_long,
    "surface_map": surface_map,
    "probe_repeatability": probe_repeatability,
    "tool_length_sensor": tool_length_sensor,
    "spindle_tram": spindle_tram,
    "surfacing_pass": surfacing_pass,
    "axis_error_map_x": axis_error_map_x,
}


def run(name: str, result: dict, ctx: dict) -> list[dict]:
    if name not in ANALYSES:
        raise KeyError(f"no analysis {name!r}")
    return ANALYSES[name](result, ctx)


# LinuxCNC (studio-bridge) analyses: config, following error, axis map (learn/lcnc_analyses.py)
# Either import order registers them: this import, or lcnc_analyses' own _register() when it was
# imported first (then it is half-loaded here and registers itself as it finishes).
try:
    import learn.lcnc_analyses  # noqa: E402,F401 - needs NoData/_prop defined above
except ImportError:  # pragma: no cover - only while lcnc_analyses is itself mid-import
    pass

# Haas (read-only adapter): what the control reports on connect, and passive spindle-load learning
from learn import haas_learn as _haas_learn  # noqa: E402

_haas_learn._register()
