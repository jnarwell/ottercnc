"""One analysis per test type. Each returns
  {"headline", "metrics", "flags", "plots", "calibration"(optional)}
and writes its plots (SVG) into the test directory.

Units: indicator readings are divisions; um = divisions x cal.um_per_div. Until C5
has run, um use the dial's nominal 12.7 um/div with no cosine correction, and the
summary says so.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

import numpy as np

from calib import Calibration
from svgplot import Series, plot

if TYPE_CHECKING:
    from executor import TestData

PIN_RADIUS_MM = 0.25 * 25.4 / 2


def run(kind: str, td: "TestData", cal: Calibration) -> dict:
    fn = ROUTINES.get(kind)
    if fn is None:
        return {"headline": f"no analysis for {kind}", "flags": []}
    out = fn(td, cal)
    out.setdefault("flags", [])
    out.setdefault("plots", [])
    out["flags"] += _common_flags(td)
    if cal is not None and "nominal" in cal.gain_source and kind not in ("noise", "ticks", "crown", "reader_vs_eye", "shim", "block"):
        out["flags"].append("GAIN_NOMINAL: um use 12.7 um/div, no cosine correction (run the G1 shim test)")
    out["touch"] = [{k: v for k, v in t.items() if k != "curve"} for t in td.touches]
    return out


def _common_flags(td: "TestData") -> list[str]:
    flags = []
    reads = [r for r in td.rows if r["kind"] in ("read", "frame")]
    if any((r["shift_px"] or 0) > 6 for r in td.rows):
        flags.append("DIAL_MOVED: the dial shifted in the image during the test")
    if any(r["conf"] is not None and r["conf"] < 1.3 for r in reads if r["kind"] == "read"):
        flags.append("LOW_CONFIDENCE: some readings had a weak needle")
    missing = [r for r in td.rows if r["kind"] == "read" and r["div"] is None]
    if missing:
        flags.append(f"MISSING_READINGS: {len(missing)} readings had no good frames "
                     "(re-measure from rec/ if needed)")
    if any(m[1] == "reader_reseed" for m in td.marks):
        flags.append("READER_SWITCHED_END: the reader jumped ~30 div mid-test; re-measure from rec/")
    tipoff = [r for r in reads if r.get("into_div") is not None and td.touches
              and r["into_div"] < -(abs(td.touches[-1]["p0_div"] - td.touches[-1]["free_div"]) - 2)]
    if tipoff:
        flags.append(f"TIP_OFF: {len(tipoff)} readings near the free position (tip may have left the surface)")
    return flags


def _save(td: "TestData", name: str, svg: str) -> str:
    (td.dir / name).write_text(svg)
    return name


def _reads(td: "TestData", kind: str = "read", pattern: str | None = None) -> list[dict]:
    rx = re.compile(pattern) if pattern else None
    return [r for r in td.rows if r["kind"] == kind and r["into_div"] is not None
            and (rx is None or rx.search(r["label"]))]


def _um(cal: Calibration, div) -> np.ndarray:
    return np.asarray(div, float) * cal.um_per_div


def _sigma_note(cal: Calibration) -> float | None:
    s = cal.reading_sigma_div()
    return None if s is None else s * cal.um_per_div


# ---- calibration analyses --------------------------------------------------------------------
def noise(td: "TestData", cal: Calibration) -> dict:
    fr = [r for r in td.rows if r["kind"] == "frame" and r["div"] is not None]
    if len(fr) < 10:
        return {"headline": "too few frames", "flags": ["NO_DATA"]}
    t = np.array([r["t"] for r in fr]) - fr[0]["t"]
    v = np.array([r["div"] for r in fr]) - fr[0]["div"]
    slope = float(np.polyfit(t, v, 1)[0]) * 60 if len(t) > 2 else 0.0
    detr = v - np.polyval(np.polyfit(t, v, 1), t)
    sig = float(np.std(detr, ddof=1))
    lost = sum(1 for r in td.rows if r["kind"] == "frame" and r["div"] is None)
    n_need = int(np.clip(np.ceil((sig / 0.1) ** 2), 3, 15))
    free = td.test.key.startswith("C0")
    calib = {"free_noise_div": round(sig, 3)} if free else {"noise_div": round(sig, 3), "n_frames": n_need}
    p = _save(td, "noise.svg", plot([Series("reading", tuple(t), tuple(v), line=True, dots=False)],
                                    f"{td.test.key}: reading with nothing moving", "s", "div from first frame"))
    flags = []
    if lost > 0.05 * (len(fr) + lost):
        flags.append(f"UNREADABLE_FRAMES: {lost} frames with no needle")
    if sig > 0.3:
        flags.append(f"NOISY: {sig:.2f} div per frame - check light, focus, camera mount")
    return {"headline": f"1 frame = {sig:.2f} div 1-sigma ({sig * cal.um_per_div:.1f} um); drift "
                        f"{slope:+.2f} div/min; average {n_need} frames per reading",
            "metrics": {"frames": len(fr), "unreadable": lost, "sigma_div": sig, "pp_div": float(np.ptp(v)),
                        "drift_div_per_min": slope, "frames_per_reading": n_need,
                        "fps": len(fr) / max(t[-1], 1e-6)},
            "flags": flags, "plots": [p], "calibration": calib}


def ticks(td: "TestData", cal: Calibration) -> dict:
    tk = td.extra.get("ticks")
    if not tk:
        return {"headline": "no tick data", "flags": ["NO_DATA"]}
    visible = tk.get("visible", 60)
    why = ([f"only {tk['found']} of {visible} visible graduations"] if tk["found"] < 0.8 * visible else []) + \
        ([f"residual {tk['residual_div_rms']:.3f} div rms (need < 0.1)"] if tk["residual_div_rms"] >= 0.1 else [])
    flags = [] if tk["ok"] else [f"TICKS_NOT_TRUSTED: {'; '.join(why) or 'uneven spacing'}"]
    if not tk["ellipse_ok"]:
        flags.append("NO_TILT_FIT: dial outline not fitted, readings not tilt-corrected")
    ecc = tk.get("once_per_turn_div")
    if ecc is not None and ecc >= 0.05:
        flags.append(f"ONCE_PER_TURN: {ecc:.2f} div at {tk['once_per_turn_phase_deg']:.0f} deg "
                     "(dial centre off the pivot; readings far from P0 carry up to twice this)")
    calib = {"tick_residual_div": round(tk["residual_div_rms"], 3), "tilt_ratio": round(tk["tilt_ratio"], 3)}
    hid = tk.get("hidden_by_needle", 0)
    found = f"{tk['found']} of {visible} graduations" + (f" ({hid} under the needle)" if hid else "")
    once = f", once-per-turn {ecc:.2f} div" if ecc is not None else ""
    return {"headline": f"{found}, spacing {tk['spacing_deg']:.2f} deg (6.00 ideal), "
                        f"residual {tk['residual_div_rms']:.3f} div rms{once}; camera tilt ratio {tk['tilt_ratio']:.3f}",
            "metrics": {k: v for k, v in tk.items() if k != "angles"}, "flags": flags,
            "plots": ["ticks.jpg"], "calibration": calib if tk["ok"] else {}}


def step_response(td: "TestData", cal: Calibration) -> dict:
    cap = td.captures.get("steps", [])
    fr = [(r["t"], r["into_div"]) for r in cap if r["kind"] == "frame" and r.get("into_div") is not None]
    if len(fr) < 20:
        return {"headline": "too few frames in the capture", "flags": ["NO_DATA"]}
    ts, vs = np.array([f[0] for f in fr]), np.array([f[1] for f in fr])
    starts = [m[0] for m in td.marks if m[1] == "move_start"][1:]  # skip the touch-off moves
    ends = [m[0] for m in td.marks if m[1] == "move_end"][1:]
    moves = [(s, e) for s, e in zip(starts, ends) if ts[0] <= s <= ts[-1]]
    noise = max(0.3, 3 * (cal.noise_div or 0.1))
    lat, settle = [], []
    for k, (s, e) in enumerate(moves):
        nxt = moves[k + 1][0] if k + 1 < len(moves) else ts[-1]
        before = vs[(ts > s - 0.5) & (ts < s)]
        after = vs[(ts > nxt - 0.5) & (ts < nxt)]
        if len(before) < 2 or len(after) < 2:
            continue
        v0, v1 = np.median(before), np.median(after)
        moved = np.nonzero((ts > s) & (np.abs(vs - v0) > noise))[0]
        if len(moved):
            lat.append(ts[moved[0]] - s)
        win = (ts > e) & (ts < nxt)
        off = np.nonzero(win & (np.abs(vs - v1) > noise))[0]
        settle.append((ts[off[-1]] - e) if len(off) else 0.0)
    if not settle:
        return {"headline": "no steps found in the capture", "flags": ["NO_DATA"]}
    rec = float(np.clip(np.percentile(settle, 90) + 0.15, 0.2, 2.0))
    p = _save(td, "step_response.svg", plot(
        [Series("reading", tuple(ts - ts[0]), tuple(vs), line=True, dots=False)],
        f"{td.test.key}: 0.1 mm steps, every frame", "s", "div from P0"))
    return {"headline": f"first visible change {np.median(lat) * 1000:.0f} ms after the command; settled "
                        f"{np.percentile(settle, 90):.2f} s after Idle (90th pct) -> settle {rec:.2f} s",
            "metrics": {"latency_s": lat, "settle_s": settle, "recommended_settle_s": rec},
            "plots": [p], "calibration": {"settle_s": round(rec, 2)}}


def reader_vs_eye(td: "TestData", cal: Calibration) -> dict:
    pairs, last = [], None
    for r in td.rows:
        if r["kind"] == "read":
            last = r
        elif r["kind"] == "prompt" and r["value"] is not None and last is not None:
            pairs.append((last["div"], float(r["value"]), last["label"]))
    if len(pairs) < 2:
        return {"headline": "need at least two eye readings", "flags": ["NO_DATA"]}
    d_reader = np.array([p[0] - pairs[0][0] for p in pairs])
    d_eye = np.array([p[1] - pairs[0][1] for p in pairs])
    diff = d_reader - d_eye
    flags = ["READER_DISAGREES: reader and eye differ by more than 0.5 div"] if np.max(np.abs(diff)) > 0.5 else []
    return {"headline": f"reader minus eye: mean {np.mean(diff[1:]):+.2f} div, worst {np.max(np.abs(diff)):.2f} div",
            "metrics": {"pairs": [{"label": p[2], "reader_change": float(a), "eye_change": float(b)}
                                  for p, a, b in zip(pairs, d_reader, d_eye)]},
            "flags": flags, "calibration": {"eye_offset_div": round(float(np.mean(diff[1:])), 3)}}


CROWN_MAX_RMS_DIV = 0.15


def crown(td: "TestData", cal: Calibration) -> dict:
    lat = "X" if td.test.touch.axis == "Y" else "Y"
    rs = _reads(td)
    if len(rs) < 9:
        return {"headline": "too few readings", "flags": ["NO_DATA"]}
    x = np.array([r[f"rel_{lat.lower()}"] for r in rs])
    v = np.array([r["into_div"] for r in rs])
    R = PIN_RADIUS_MM
    best = None
    for x0 in np.arange(-0.8, 0.8001, 0.002):
        dx = np.clip(x - x0, -R * 0.999, R * 0.999)
        sag = R - np.sqrt(R * R - dx * dx)
        A = np.column_stack([np.ones_like(sag), -sag])
        coef, *_ = np.linalg.lstsq(A, v, rcond=None)
        res = v - A @ coef
        rms = float(np.sqrt(np.mean(res ** 2)))
        if best is None or rms < best[0]:
            best = (rms, x0, coef, res)
    rms, x0, (c, k), res = best
    flags = []
    if not 30 < k < 120:
        flags.append(f"GAIN_IMPLAUSIBLE: {k:.1f} div/mm")
    um_div = 1000.0 / k
    cosf = k / (1000.0 / 12.7)
    xs = np.linspace(x.min(), x.max(), 120)
    model = c - k * (R - np.sqrt(R * R - np.clip(xs - x0, -R * .999, R * .999) ** 2))
    if rms > CROWN_MAX_RMS_DIV:  # a circle does not explain it: drag, lost motion or a bad pin model
        flags = flags + [f"BAD_FIT: residual {rms:.2f} div > {CROWN_MAX_RMS_DIV}; gain not taken"]
    p = _save(td, "crown.svg", plot([Series("reading", tuple(x), tuple(v)),
                                     Series("circle fit", tuple(xs), tuple(model), line=True, dots=False)],
                                    f"{td.test.key}: pin crown sweep", f"{lat} from P0 (mm)", "div into tip"))
    return {"headline": f"1 div = {um_div:.2f} um (nominal 12.70; cosine factor {cosf:.3f}); crown at "
                        f"{lat}{x0:+.3f} mm; fit residual {rms:.2f} div",
            "metrics": {"div_per_mm": k, "um_per_div": um_div, "cosine_factor": cosf, "crown_mm": x0,
                        "fit_rms_div": rms, "pin_radius_mm": R},
            "flags": flags, "plots": [p],
            "calibration": {} if flags else {"um_per_div": round(um_div, 3),
                                             "gain_source": f"C5 crown sweep, pin r={R:.4f} mm nominal"}}


# ---- machine analyses ----------------------------------------------------------------------
def repeat(td: "TestData", cal: Calibration) -> dict:
    rs = _reads(td, pattern=r"^P0 ")
    if len(rs) < 3:
        return {"headline": "too few returns", "flags": ["NO_DATA"]}
    u = _um(cal, [r["into_div"] for r in rs])
    s = float(np.std(u, ddof=1))
    p = _save(td, "repeat.svg", plot([Series("return to P0", tuple(range(len(u))), tuple(u), line=True)],
                                     f"{td.test.key}: returns to P0", "return #", "um into tip"))
    floor = _sigma_note(cal)
    flags = [f"AT_NOISE_FLOOR: spread is within 3x reading noise ({floor:.1f} um)"] if floor and s < 3 * floor else []
    return {"headline": f"repeatability {s:.1f} um 1-sigma, range {np.ptp(u):.1f} um over {len(u)} returns",
            "metrics": {"sigma_um": s, "range_um": float(np.ptp(u)), "values_um": u.tolist()},
            "flags": flags, "plots": [p]}


def reversal(td: "TestData", cal: Calibration) -> dict:
    a = _um(cal, [r["into_div"] for r in _reads(td, pattern="arrive-in")])
    b = _um(cal, [r["into_div"] for r in _reads(td, pattern="arrive-out")])
    if len(a) < 2 or len(b) < 2:
        return {"headline": "too few readings", "flags": ["NO_DATA"]}
    lm = float(np.mean(a) - np.mean(b))
    p = _save(td, "reversal.svg", plot([Series("arrive moving in", tuple(range(len(a))), tuple(a)),
                                        Series("arrive moving out", tuple(range(len(b))), tuple(b))],
                                       f"{td.test.key}: arriving at P0 from each side", "cycle", "um into tip"))
    return {"headline": f"lost motion {abs(lm):.1f} um (in {np.mean(a):+.1f}, out {np.mean(b):+.1f}); "
                        f"spread in {np.std(a, ddof=1):.1f} / out {np.std(b, ddof=1):.1f} um",
            "metrics": {"lost_motion_um": lm, "in_um": a.tolist(), "out_um": b.tolist(),
                        "sigma_in_um": float(np.std(a, ddof=1)), "sigma_out_um": float(np.std(b, ddof=1))},
            "plots": [p]}


def linearity(td: "TestData", cal: Calibration) -> dict:
    rs = [r for r in _reads(td) if re.search(r" (in|out) ", r["label"])]
    if len(rs) < 6:
        return {"headline": "too few readings", "flags": ["NO_DATA"]}
    cmd = np.array([r["depth_mm"] for r in rs]) * 1000
    u = _um(cal, [r["into_div"] for r in rs])
    slope, icpt = np.polyfit(cmd, u, 1)
    res = u - (slope * cmd + icpt)
    ins = np.array([" in " in r["label"] for r in rs])
    hyst = []
    for c in np.unique(np.round(cmd)):
        ui, uo = u[(np.round(cmd) == c) & ins], u[(np.round(cmd) == c) & ~ins]
        if len(ui) and len(uo):
            hyst.append(float(np.mean(ui) - np.mean(uo)))
    ph = 2 * np.pi * cmd / 200.0  # one full step = 0.2 mm
    A = np.column_stack([np.sin(ph), np.cos(ph), np.sin(2 * ph), np.cos(2 * ph)])
    co, *_ = np.linalg.lstsq(A, res, rcond=None)
    amp_full, amp_half = float(np.hypot(co[0], co[1])), float(np.hypot(co[2], co[3]))
    p1 = _save(td, "loop.svg", plot([Series("moving in", tuple(cmd[ins]), tuple(u[ins])),
                                     Series("moving out", tuple(cmd[~ins]), tuple(u[~ins])),
                                     Series("1:1", (cmd.min(), cmd.max()), (cmd.min() * slope + icpt, cmd.max() * slope + icpt), line=True, dots=False)],
                                    f"{td.test.key}: measured vs commanded", "commanded into tip (um)", "measured (um)"))
    p2 = _save(td, "residual.svg", plot([Series("moving in", tuple(cmd[ins]), tuple(res[ins])),
                                         Series("moving out", tuple(cmd[~ins]), tuple(res[~ins]))],
                                        f"{td.test.key}: residual from straight line", "commanded (um)", "um"))
    return {"headline": f"measured/commanded {slope:.3f}; hysteresis {np.mean(hyst) if hyst else float('nan'):.1f} um; "
                        f"microstep pattern {amp_full:.1f} um per full step, {amp_half:.1f} um at half; residual "
                        f"{np.std(res):.1f} um rms",
            "metrics": {"slope": float(slope), "hysteresis_um": hyst, "residual_rms_um": float(np.std(res)),
                        "fullstep_amp_um": amp_full, "halfstep_amp_um": amp_half},
            "plots": [p1, p2]}


SPEED_MOVE_MM = 0.1      # M4 cycle length
SPEED_MIN_FRAMES = 3     # a move must span this many frames for its peak to be seen


def speed(td: "TestData", cal: Calibration) -> dict:
    by: dict[float, dict[str, list[float]]] = {}
    for r in _reads(td):
        m = re.match(r"F(\d+(?:\.\d+)?) arrive-(in|out)", r["label"])
        if m:
            by.setdefault(float(m.group(1)), {"in": [], "out": []})[m.group(2)].append(r["into_div"] * cal.um_per_div)
    if not by:
        return {"headline": "no readings", "flags": ["NO_DATA"]}
    fs = sorted(by)
    peaks = {}
    for f in fs:
        cap = td.captures.get(f"F{f:g}", [])
        v = [r["into_div"] for r in cap if r["kind"] == "frame" and r.get("into_div") is not None]
        ts = [r["t"] for r in cap if r["kind"] == "frame"]
        frame_s = float(np.median(np.diff(ts))) if len(ts) > 2 else float("inf")
        if v and SPEED_MOVE_MM / f * 60.0 >= SPEED_MIN_FRAMES * frame_s:
            peaks[f] = float(np.max(v) * cal.um_per_div)
    p = _save(td, "speed.svg", plot([Series("arrive moving in", tuple(fs), tuple(np.mean(by[f]["in"]) for f in fs), line=True),
                                     Series("arrive moving out", tuple(fs), tuple(np.mean(by[f]["out"]) for f in fs), line=True),
                                     ] + ([Series("peak during 0.1 mm in", tuple(peaks), tuple(peaks.values()), line=True)]
                                          if peaks else []),
                                    f"{td.test.key}: where it stops vs feed", "feed (mm/min)", "um"))
    spread = max(np.mean(by[f][k]) for f in fs for k in ("in", "out")) - min(np.mean(by[f][k]) for f in fs for k in ("in", "out"))
    seen = max(peaks) if peaks else None
    tail = (f"peak during the 0.1 mm move seen up to {seen:g} mm/min ({peaks[seen]:.1f} um); faster moves end "
            f"between camera frames, so overshoot there is not measured") if seen else \
        "every move ends between camera frames: overshoot not measured"
    return {"headline": f"stop position varies {spread:.1f} um across {fs[0]:g}-{fs[-1]:g} mm/min; {tail}",
            "metrics": {"by_feed": {str(f): {k: float(np.mean(v)) for k, v in by[f].items()} for f in fs},
                        "peak_um": peaks}, "plots": [p]}


def excursion(td: "TestData", cal: Calibration) -> dict:
    base = _reads(td, pattern="^P0 start")
    rs = _reads(td, pattern="^return ")
    if not base or not rs:
        return {"headline": "no readings", "flags": ["NO_DATA"]}
    b = base[0]["into_div"]
    d = np.array([float(r["label"].split()[1]) for r in rs])
    e = _um(cal, [r["into_div"] - b for r in rs])
    p = _save(td, "excursion.svg", plot([Series("return error", tuple(d), tuple(e))],
                                        f"{td.test.key}: return error after travelling away", "distance (mm)", "um"))
    return {"headline": "return error " + ", ".join(f"{dd:g} mm: {np.mean(e[d == dd]):+.1f}" for dd in np.unique(d)) + " um",
            "metrics": {"distance_mm": d.tolist(), "error_um": e.tolist()}, "plots": [p]}


def drift(td: "TestData", cal: Calibration) -> dict:
    rs = _reads(td, pattern="^hold")
    if len(rs) < 3:
        return {"headline": "too few readings", "flags": ["NO_DATA"]}
    t = (np.array([r["t"] for r in rs]) - rs[0]["t"]) / 60
    u = _um(cal, [r["into_div"] for r in rs])
    slope = float(np.polyfit(t, u, 1)[0])
    shift = None
    if len(td.touches) >= 2 and td.touches[0]["contact_mpos"] is not None:
        shift = (td.touches[1]["contact_mpos"] - td.touches[0]["contact_mpos"]) * 1000
    p = _save(td, "drift.svg", plot([Series("at P0", tuple(t), tuple(u), line=True)],
                                    f"{td.test.key}: holding still", "min", "um into tip"))
    return {"headline": f"drift {slope:+.2f} um/min, total {u[-1] - u[0]:+.1f} um over {t[-1]:.1f} min"
                        + (f"; contact moved {shift:+.0f} um (controller coordinates)" if shift is not None else ""),
            "metrics": {"slope_um_per_min": slope, "total_um": float(u[-1] - u[0]), "contact_shift_um": shift},
            "plots": [p]}


def stiffness(td: "TestData", cal: Calibration) -> dict:
    forces = {r["label"]: r["value"] for r in td.rows if r["kind"] == "prompt" and r["label"].startswith("force_N_")}
    holds: dict[str, list[float]] = {}
    for r in td.rows:
        if r["kind"] == "frame" and r["into_div"] is not None:
            holds.setdefault(r["label"], []).append(r["into_div"])
    pts = []
    for k in range(len(forces)):
        f = forces.get(f"force_N_{k}")
        hold = [h for lbl, h in holds.items() if lbl.startswith(f"HOLD {k} ")]
        if f is None or not hold:
            continue
        h = np.array(hold[0])
        mid = h[len(h) // 5: -len(h) // 5 or None]
        z = [np.mean(holds[z]) for z in (f"zero {k}", f"zero {k + 1}") if z in holds]
        if not len(mid) or not z:
            continue
        pts.append((float(f), float((np.mean(mid) - np.mean(z)) * cal.um_per_div)))
    if len(pts) < 3:
        return {"headline": "need at least three loads with typed forces", "flags": ["NO_DATA"]}
    F, D = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
    slope = float(np.polyfit(F, D, 1)[0])
    p = _save(td, "stiffness.svg", plot([Series("deflection", tuple(F), tuple(D), line=True)],
                                        f"{td.test.key}: deflection at the tool vs force", "N", "um"))
    what = "mount give" if td.test.key.startswith("F0") else "compliance"
    return {"headline": f"{what} {slope:.2f} um/N -> stiffness {1 / slope if slope else float('inf'):.2f} N/um",
            "metrics": {"points": pts, "um_per_N": slope}, "plots": [p]}


SHIM_MAX_SPREAD_DIV = 0.3   # the three shim steps must agree this well
GAIN_PLAUSIBLE_UM = (8.0, 20.0)  # 12.7 nominal; a cosine error only makes it larger


def shim(td: "TestData", cal: Calibration) -> dict:
    t_mm = next((r["value"] for r in td.rows if r["kind"] == "prompt" and r["label"] == "shim_mm"), None)
    bare = {int(r["label"].split()[1]): r["into_div"] for r in _reads(td, pattern=r"^bare \d+$")}
    shim_r = {int(r["label"].split()[1]): r["into_div"] for r in _reads(td, pattern=r"^shim \d+$")}
    steps = [shim_r[k] - (bare[k] + bare[k + 1]) / 2 for k in sorted(shim_r) if k in bare and k + 1 in bare]
    if t_mm is None or len(steps) < 2:
        return {"headline": "need the shim thickness and at least two shim-in/out cycles", "flags": ["NO_DATA"]}
    st = np.array(steps)
    um_div = float(t_mm) * 1000.0 / float(np.mean(st))
    spread = float(np.ptp(st))
    flags = []
    if spread > SHIM_MAX_SPREAD_DIV:
        flags.append(f"SHIM_UNSTEADY: steps differ by {spread:.2f} div (shim seated differently?)")
    if not GAIN_PLAUSIBLE_UM[0] <= um_div <= GAIN_PLAUSIBLE_UM[1]:
        flags.append(f"GAIN_IMPLAUSIBLE: {um_div:.2f} um/div")
    drift = float(bare[max(bare)] - bare[0]) if len(bare) > 1 else 0.0
    p = _save(td, "shim.svg", plot([Series("shim step", tuple(range(len(st))), tuple(st), line=True)],
                                   f"{td.test.key}: reading change with the shim in", "cycle", "div"))
    rel = float(np.std(st, ddof=1) / np.sqrt(len(st)) / np.mean(st))
    return {"headline": f"1 div = {um_div:.2f} um +/- {um_div * rel:.2f} (nominal 12.70, factor "
                        f"{12.7 / um_div:.3f}); shim {t_mm:.4f} mm moved the needle {np.mean(st):.2f} div; "
                        f"bare drift {drift:+.2f} div",
            "metrics": {"shim_mm": float(t_mm), "steps_div": st.tolist(), "um_per_div": um_div,
                        "cosine_factor": 12.7 / um_div, "bare_drift_div": drift},
            "flags": flags, "plots": [p],
            "calibration": {} if flags else {"um_per_div": round(um_div, 3),
                                             "gain_source": f"G1 shim {t_mm:.4f} mm (micrometer), "
                                                            f"{td.test.touch.axis} setup"}}


BLOCK_DIFF_MM = 2.0 * 25.4  # 3 in side minus 1 in side, nominal


def block(td: "TestData", cal: Calibration) -> dict:
    t = td.test.touch
    tc = td.touches
    if len(tc) < 3 or any(x.get("p0_mpos") is None for x in tc):
        return {"headline": "need touches on both sides of the block", "flags": ["NO_DATA"]}
    # the tip's surface sits at (free position - deflection); the pin face at the controller
    # position; so block length = -toward * mpos + deflection + const
    def length(x: dict) -> float:
        defl = abs(x["p0_div"] - x["free_div"]) * cal.um_per_div / 1000.0
        return -t.toward * x["p0_mpos"] + defl
    ls = [length(x) for x in tc]
    split = max(range(1, len(ls)), key=lambda i: abs(ls[i] - ls[i - 1]))  # the block turn
    a, b = np.array(ls[:split]), np.array(ls[split:])
    d = float(np.mean(b) - np.mean(a))
    err_um = (d - BLOCK_DIFF_MM) * 1000.0
    ppm = err_um / BLOCK_DIFF_MM * 1000.0
    rep = [float(np.ptp(g) * 1000.0) for g in (a, b) if len(g) > 1]
    flags = ["BLOCK_NOMINAL: block sides taken as exactly 1.000 and 3.000 in; check the block's grade"]
    if abs(err_um) > 500:
        flags.append(f"BLOCK_MISPLACED?: {err_um:+.0f} um off - was the block turned 1 in -> 3 in and square?")
    return {"headline": f"{t.axis} moved {d:.4f} mm (controller) across {BLOCK_DIFF_MM:.1f} mm of block: "
                        f"{err_um:+.1f} um ({ppm:+.0f} ppm; + = controller travel longer than the block); "
                        f"touch repeat {', '.join(f'{r:.1f}' for r in rep)} um",
            "metrics": {"controller_mm": d, "block_mm": BLOCK_DIFF_MM, "error_um": err_um, "ppm": ppm,
                        "lengths_mm": ls, "touch_repeat_um": rep,
                        "steps_per_mm_if_true": 40.0 * d / BLOCK_DIFF_MM},
            "flags": flags}


ROUTINES = {"shim": shim, "block": block, "noise": noise, "ticks": ticks, "step_response": step_response,
            "reader_vs_eye": reader_vs_eye, "crown": crown, "repeat": repeat, "reversal": reversal,
            "linearity": linearity, "speed": speed, "excursion": excursion, "drift": drift,
            "stiffness": stiffness}

from analyze_more import ROUTINES as _MORE  # noqa: E402  (G3, M5b, M7, H1 live in analyze_more.py)

ROUTINES.update(_MORE)


def sound(td: "TestData", cal) -> dict:
    """Each Listen span cut from the day's recording (<day>/rec/audio) and measured: spindle
    speed for 'spindle dial N', taps and ringing modes for 'tap ...', level otherwise."""
    from pathlib import Path as _P
    import soundsuite
    # the server says where it records (gserve: <day>/rec/audio; --sim: sim-runs/<day>/rec/audio)
    audio = _P(td.extra["audio_dir"]) if td.extra.get("audio_dir") else _P(td.extra.get("root", ".")).parent / "rec" / "audio"
    starts = {}
    rows = []
    pending_move = None
    for t, kind, label in td.marks:
        if kind == "move_start":  # S3: each Move/Path is one span, labelled by its axis and feed
            first = label.split(";")[0]
            pending_move = (t, f"move {first[0]} {'x'.join(sorted({m[m.index('F'):] for m in label.split(';')}))} "
                               f"({len(label.split(';'))} moves)")
            continue
        if kind == "move_end" and pending_move is not None:
            t0, kind, label = pending_move[0], "listen_end", pending_move[1]
            starts[label] = t0
            pending_move = None
        if kind == "listen_start":
            starts[label] = t
        elif kind == "listen_end" and label in starts:
            row = {"label": label, "start": starts.pop(label), "end": t}
            try:
                row.update(soundsuite.analyse(label, soundsuite.audio_between(audio, row["start"], t)))
            except (LookupError, ValueError) as exc:
                row["error"] = str(exc)
            rows.append(row)
    parts = []
    for r in rows:
        if "rpm" in r:
            parts.append(f"dial {r.get('dial')}: {r['rpm']:,.0f} rpm" if r.get("rpm") else f"{r['label']}: not heard")
        elif "step_hz" in r:
            parts.append(f"{r['label'].split(' (')[0]}: {r['level_db']} dB, stepper {r['step_hz']} Hz "
                         f"+{r['step_line_db']} dB")
        elif "taps" in r:
            parts.append(f"{r['label']}: {r['taps']} taps, modes {[m['hz'] for m in r.get('modes', [])[:3]]} Hz")
        elif "error" in r:
            parts.append(f"{r['label']}: {r['error']}")
    flags = [f"NO_AUDIO: {r['label']}" for r in rows if "error" in r]
    return {"headline": "; ".join(parts) or "no listen spans", "segments": rows, "flags": flags,
            "audio_dir": str(audio)}


ROUTINES["sound"] = sound
