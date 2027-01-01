"""Design-for-manufacture checks for one job on this machine.

Geometry: does the work fit the stock, can the tool reach every feature, does any
cutting move leave the region it is allowed to cut (a gouge check on the real moves).
Machine: cycle time from the controller's own accel limits, and the size errors the
fitted model predicts (tool push-off from cutting force over the measured stiffness,
lost motion at reversals). Predictions say what they rest on.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import shapely

from cam import stocksim
from cam.ops import GOUGE_TOL, _Allowed

MODEL = Path(__file__).resolve().parent.parent / "models" / "shapeoko4xl.json"
KC_AL = 800.0  # N/mm2: specific cutting force, 6061 at small chip thickness (conservative)
STIFFNESS_N_MM = 74.0  # measured loop (machine + gauge + clamp) on Y, 2026-12-17; machine alone is stiffer


@dataclass
class Report:
    job: str
    ok: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)
    predictions: dict = field(default_factory=dict)
    cycle_s: float = 0.0
    heightmap: object = None

    def err(self, s):
        self.ok = False
        self.errors.append(s)

    def text(self) -> str:
        lines = [f"DFM: {self.job}: {'OK' if self.ok else 'NOT OK'}"]
        lines += [f"  ERROR  {s}" for s in self.errors]
        lines += [f"  WARN   {s}" for s in self.warnings]
        lines += [f"  info   {s}" for s in self.info]
        for k, v in self.predictions.items():
            lines.append(f"  predict {k}: {v}")
        return "\n".join(lines)


def _model() -> dict:
    try:
        return json.loads(MODEL.read_text())
    except (OSError, ValueError):
        return {}


def cycle_time(moves, accel: float = 500.0) -> float:
    """Seconds: each segment at its feed, plus a stop-start at every sharp corner (Grbl's
    junction deviation lets gentle corners flow)."""
    t, prev_dir = 0.0, None
    for (a, b) in zip(moves, moves[1:]):
        d = math.dist(a[:3], b[:3])
        if d < 1e-9:
            continue
        v = b[3] / 60.0
        t += d / v
        u = tuple((b[i] - a[i]) / d for i in range(3))
        if prev_dir is not None:
            cos = sum(p * q for p, q in zip(u, prev_dir))
            if cos < 0.7:  # > ~45 deg: near stop
                t += v / accel
        prev_dir = u
    return t


def _samples(moves, step: float = 0.25):
    """Points every <= step mm along the moves, only where the tool is below Z 0."""
    a = np.asarray([m[:3] for m in moves], dtype=float)
    if len(a) < 2:
        return np.zeros((0, 3))
    p0, p1 = a[:-1], a[1:]
    keep = (p0[:, 2] < 0) | (p1[:, 2] < 0)
    p0, p1 = p0[keep], p1[keep]
    n = np.maximum(1, np.ceil(np.hypot(*(p1[:, :2] - p0[:, :2]).T) / step).astype(int))
    seg = np.repeat(np.arange(len(n)), n + 1)
    t = np.concatenate([np.arange(k + 1) / k for k in n])
    pts = p0[seg] + (p1[seg] - p0[seg]) * t[:, None]
    return pts[pts[:, 2] < 0]


def gouges(op, sample: float = 0.25) -> int:
    """Cutting samples where the tool centre is outside the region it may be in.
    vcarve: inside the art inset by depth * tan(half angle); pocket/bore: inside the area
    inset by the tool radius; slot: on the centre line; profile: at least the tool radius away from every part."""
    pts = _samples(op.moves, sample)
    if not len(pts):
        return 0
    t, kind = op.tool, op.meta.get("kind")
    x, y, z = pts.T
    if kind == "vcarve":
        allowed = _Allowed(op.area, t.vee_k())
        band = np.floor(np.maximum(0.0, -z * t.vee_k() - GOUGE_TOL) / allowed.band + 1e-9)
        bad = 0
        for b in np.unique(band):
            m = band == b
            bad += int((~shapely.contains_xy(allowed.at((b * allowed.band + GOUGE_TOL) / t.vee_k()),
                                             x[m], y[m])).sum())
        return bad
    if kind == "drill":  # a drill or spot drill: on the hole's centre, straight down
        g = op.area.centroid.buffer(GOUGE_TOL)
        shapely.prepare(g)
        return int((~shapely.contains_xy(g, x, y)).sum())
    if kind in ("pocket", "bore"):
        g = op.area.buffer(-t.r + GOUGE_TOL)
        shapely.prepare(g)
        return int((~shapely.contains_xy(g, x, y)).sum())
    if kind == "slot":  # tool centre on the slot's centre line
        g = op.meta["line"].buffer(GOUGE_TOL)
        shapely.prepare(g)
        return int((~shapely.contains_xy(g, x, y)).sum())
    if kind == "profile":
        g = op.meta["part"].buffer(t.r - GOUGE_TOL)
        shapely.prepare(g)
        return int(shapely.contains_xy(g, x, y).sum())
    raise ValueError(f"{op.name}: unknown op kind {kind!r}: cannot gouge-check")


EDGE_PAST_MIN_MM = 6.35
LEFT_EDGE_MM = 0.2    # the heightmap's own blur at a wall (0.1 mm cells)
LEFT_DEEP_MM = 0.05


def left_standing(op, hm) -> float:
    """mm2 of a pocket or hole the cutter fits into that is still higher than its floor once the whole
    program has run: the check that the program makes the shape, not only that it stays inside it."""
    if hm is None or op.meta.get("kind") not in ("pocket", "bore") or op.tool.kind != "flat":
        return 0.0
    r = op.tool.r
    fits = op.area.buffer(-r).buffer(r - LEFT_EDGE_MM)
    if fits.is_empty:
        return 0.0
    x0, y0, x1, y1 = fits.bounds
    i = np.flatnonzero((hm.cx >= x0) & (hm.cx <= x1))
    j = np.flatnonzero((hm.cy >= y0) & (hm.cy <= y1))
    if not len(i) or not len(j):
        return 0.0
    X, Y = np.meshgrid(hm.cx[i], hm.cy[j], indexing="ij")
    shapely.prepare(fits)
    high = hm.h[np.ix_(i, j)] > max(-op.depth, hm.floor) + LEFT_DEEP_MM
    n = int((high & shapely.contains_xy(fits, X, Y)).sum())
    return n * float(hm.cx[1] - hm.cx[0]) * float(hm.cy[1] - hm.cy[0])


def _rapid_in_material(op) -> int:
    """Moves at a rapid feed that go sideways or down while below the top face."""
    n = 0
    for a, b in zip(op.moves, op.moves[1:]):
        if b[2] < 0 and b[2] <= a[2] + 1e-9 and b[3] > op.tool.feed:
            n += 1
    return n


def check(job, progress=None, below_mm: float = 0.3, under: str = "the spoilboard") -> Report:
    """progress(fraction): the ramp check (the slow part) reports as it goes. below_mm: how far a
    through-cut may go under the stock (what is under it, `under`, says so: intent.stack)."""
    r = Report(job.name)
    st = job.stock
    model = _model()
    out = st.outline()
    for op in job.ops:
        if not op.moves:
            r.err(f"{op.name}: no toolpath ({'; '.join(op.notes)})")
            continue
        zmin = min(m[2] for m in op.moves)
        kind = op.meta.get("kind")
        # an open edge (a rabbet, a dado, facing) runs the cutter past the stock by up to its own width; further out
        # is a mistyped position. What stands beside the stock is checked on its own (intent.stack.check).
        past = max(op.tool.dia, EDGE_PAST_MIN_MM)
        if kind != "profile" and not out.buffer(past).contains(op.area):
            r.err(f"{op.name}: cut area runs off the stock")
        cut = _samples(op.moves)
        if len(cut) and kind != "profile":
            # tool envelope at the top face: vee = radius at that depth, flat = full radius
            rr = -cut[:, 2] * op.tool.vee_k() if op.tool.kind == "vee" else np.full(len(cut), op.tool.r)
            over = np.max([rr - cut[:, 0], rr - cut[:, 1], cut[:, 0] + rr - st.x, cut[:, 1] + rr - st.y], axis=0)
            off = (over > past + op.tool.r + 1e-3).sum()
            if not off and (over > 1e-3).any():
                r.warnings.append(f"{op.name}: the cutter runs {over.max():.1f} mm past the stock edge: keep clamps clear of it")
            if off:
                r.err(f"{op.name}: {off} cutting samples reach past the stock edge")
        if kind == "profile" and not out.buffer(1e-6).contains(op.meta["part"].buffer(op.tool.dia)):
            r.warnings.append(f"{op.name}: the cutter runs past the stock edge (clamps?)" + (
                f"; tabs there hold on to nothing, so the part can come loose: use stock at least {op.tool.dia + 5:.0f} mm "
                "bigger on every side" if op.meta.get("tabs") else ""))
        if -zmin > op.tool.flute_len:
            r.err(f"{op.name}: depth {-zmin:.2f} mm deeper than the flutes ({op.tool.flute_len} mm)")
        if -zmin > st.z + below_mm + 1e-6:
            r.err(f"{op.name}: depth {-zmin:.2f} mm cuts more than {below_mm:g} mm into {under}")
        elif -zmin > st.z:
            r.warnings.append(f"{op.name}: cuts {(-zmin - st.z):.2f} mm into {under} (through-cut)")
        g = gouges(op)
        if g:
            r.err(f"{op.name}: {g} cutting samples outside the allowed region (gouge)")
        else:
            r.info.append(f"{op.name}: gouge check 0 of {len(cut)} samples outside")
        # a peck cycle goes back down its own drilled hole at the rapid rate (the control's G73 / G83)
        if kind != "drill" and (n := _rapid_in_material(op)):
            r.err(f"{op.name}: {n} rapid-feed moves below the top face")
        for n in op.notes:
            (r.warnings if "uncut" in n or "too small" in n else r.info).append(f"{op.name}: {n}")
        if kind != "drill":
            _predict(r, op, model)
    drilling = job.tool.kind in ("drill", "spot")
    # a drill goes straight down: that is how it cuts (the ramp rule is for end mills)
    bad, r.heightmap = ([], None) if drilling else stocksim.check(job.moves(), job.tool, st, progress=progress)
    if drilling:
        r.info.append("drill: straight down on each hole's centre (no ramp check)")
    elif bad:
        w = max(bad, key=lambda e: e.engaged)
        r.err(f"{len(bad)} moves enter material steeper than {stocksim.RAMP_DEG:g} deg "
              f"(worst {w.engaged:.3f} mm down over {w.run:.3f} mm at X{w.x:.2f} Y{w.y:.2f} Z{w.z:.3f})")
    else:
        r.info.append(f"ramp check (heightmap): every entry into material <= {stocksim.RAMP_DEG:g} deg; "
                      f"steepest descent below Z0 {stocksim.raw_max_descent_deg(job.moves()):.0f} deg, "
                      f"in air")
    for op in job.ops:
        if op.moves and (left := left_standing(op, r.heightmap)) > 0.5:
            r.err(f"{op.name}: {left:.1f} mm2 of it is left uncut above the floor")
    t = sum(cycle_time(op.moves) for op in job.ops)
    r.cycle_s = t
    r.predictions["cycle time"] = f"{t / 60:.1f} min (feeds + a stop at each sharp corner)"
    r.info.append(f"tool {job.tool.name}; router dial {job.tool.router_dial}; spindle by hand")
    return r


def _predict(r: Report, op, model: dict) -> None:
    t = op.tool
    rpm = 10000.0
    fz = t.feed / (rpm * t.flutes)
    ap = min(t.doc, op.depth)
    if t.kind == "flat":
        # slotting worst case: ~1 tooth engaged, mean chip ~ 2/pi fz
        F = KC_AL * ap * (2 / math.pi) * fz
    else:
        F = KC_AL * ap * ap * t.vee_k() * 0.5 * (2 / math.pi) * fz * 4
    defl_um = 1000 * F / STIFFNESS_N_MM
    lm = {a.get("name"): a.get("lost_motion_um", 0.0) for a in model.get("axes", [])}
    r.predictions[f"{op.name} cutting force"] = f"~{F:.1f} N at {fz * 1000:.0f} um/tooth ({rpm:.0f} rpm assumed)"
    r.predictions[f"{op.name} push-off"] = (f"~{defl_um:.0f} um at the wall (force / {STIFFNESS_N_MM:.0f} N/mm "
                                            f"loop; machine alone is stiffer, so an upper bound)")
    if op.name.startswith(("bore", "profile", "pocket")):
        r.predictions[f"{op.name} reversal marks"] = (
            f"lost motion X {lm.get('X', 0):.0f} um, Y {lm.get('Y', 0):.1f} um (model): without "
            f"compensation a closed contour shrinks by that much per axis (bores and pockets "
            f"smaller, bosses smaller) with steps at the quadrants; the runner's comp removes "
            f"it to within one 25 um step")
