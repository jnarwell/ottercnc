"""The fitted cutting model, vectorised (numpy arrays broadcast everywhere).

Physics (EDGE.md, deflection_fit.py, the 2026-12-19 chatter map):

- The carriage modes (~20 Hz) sit far below tooth pass, so the tool feels the MEAN force.
  Side force F = K * ap * h_eff * E(x), with x = ae/D, h_eff = fz * g(x) the peak chip
  (chip thinning g(x) = 2 sqrt(x(1-x)) below half immersion, else 1) and E(x) = x / g(x),
  so F = K * ap * fz * x: proportional to removal per tooth. K (N/mm^2) is per
  material|tool from the profile (deflection_fit.py fits it from the chatter-map wander).
- Wall drift = F * (1/k_axis + tool compliance). At a fixed feed, a higher rpm thins the
  chip (fz = feed / (rpm z)) and cuts F proportionally: the chatter-map lesson.
- Chatter: the measured full-slot onset depth per dial (profile chatter_onset_ap_mm);
  partial immersion raises it ~1/x (zero-order directional factor), capped at 10x.
- Limits on feed: chip ceiling, deflection budget, machine/runner rate, spindle power, and
  (for roughing before a finish pass) the finishing allowance. A floor: the minimum chip
  (below it the edge rubs). Feasibility: chatter, surface-speed (heat), tool wear.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from intent.profile import Profile, first_row, learn_test
from intent.spec import Material

COMP_MAX_MM = 0.015          # largest deflection pre-offset: inside dfm's 0.02 mm gouge band (cam.ops.GOUGE_TOL)
CHATTER_SF = 0.8             # use at most this share of the measured onset depth
CHATTER_SF_FINE = 0.6        # ... for a "fine" finish
X_FLOOR = 0.1                # immersion floor for the 1/x stability scaling
FZ_MAX_PER_D = 0.013         # chip ceiling in 6061: 0.013 * D (1/8 in -> 0.041 mm, EDGE.md calls 0.055 aggressive)
TAYLOR_N = 0.3               # tool-life exponent (carbide), default
T_REF_MIN = 60.0             # tool life (min) at the material's vc ceiling, default
REF_DIAL = "1"
# the stick-outs behind the profile's deflection_tool_mm_per_n estimate (its source: "cantilever
# estimate (E 600 GPa, core 0.8 D, stickout 15/20/8 mm)"); a tool held at another stick-out scales
# by (L / L_ref)^3 (cantilever tip compliance L^3 / 3EI) until its assembly is measured
REF_STICKOUT_MM = {"102": 15.0, "201": 20.0, "112": 8.0}
CARBIDE_E_N_MM2 = 600_000.0   # the same estimate's E (600 GPa)
CORE_RATIO = 0.8              # ... and core diameter (0.8 D)

LIMITS = ("chip_max", "deflection", "machine_rate", "power", "allowance")  # feed ceilings
GATES = ("chatter", "min_chip", "heat", "tool_wear", "tolerance")       # yes/no feasibility

# which profile params each constraint rests on
RESTS_ON = {
    "chip_max": ["tool library (cam/tools.py)", "spindle_dial_rpm", "runout_um (tool library, measured)"],
    "deflection": ["cut_force_k_n_per_mm2", "stiffness_x_n_per_mm", "stiffness_y_n_per_mm",
                   "deflection_tool_mm_per_n", "stickout_mm (tool library)", "spindle_dial_rpm"],
    "machine_rate": ["max_rate_x_mm_min", "max_rate_y_mm_min", "runner_feed_cap_xy_mm_min"],
    "power": ["spindle_power_w"],
    "allowance": ["cut_force_k_n_per_mm2", "stiffness_x_n_per_mm"],
    "chatter": ["chatter_onset_ap_mm", "spindle_dial_rpm"],
    "min_chip": ["spindle_dial_rpm"],
    "heat": ["spindle_dial_rpm"],
    "ramp": ["runner_feed_cap_z_mm_min"],
    "rapid": ["max_rate_x_mm_min", "runner_feed_cap_xy_mm_min"],
    "link": ["tool library (cam/tools.py)"],
    # V-bits: the chip per tooth of the tool library's chart feed (Carbide 3D's 6061 chart at
    # dial 1), held as rpm changes; no measured force or chatter model for V-bits yet
    "chip_chart": ["tool library (cam/tools.py)", "spindle_dial_rpm"],
    "pin": ["the feature's pin (your choice)"],
    # twist and spot drills: the drill maker's chart speed and feed (intent/drilling.py), no force model
    "drill_chart": ["drill maker's chart (intent/drilling.py)", "spindle_max_rpm"],
}


@dataclass(frozen=True)
class Machine:
    """The profile numbers the model needs, resolved once (with their confidences)."""
    profile: Profile
    k_x: float
    k_y: float
    lm_x_um: float
    lm_y_um: float
    step_mm: float
    feed_xy_max: float
    feed_z_max: float
    accel_xy: float
    power_w: float
    dial_rpm: dict
    continuous: bool = False  # a programmable spindle (S word): dial_rpm is a grid of speeds, not router dials

    @staticmethod
    def of(p: Profile) -> "Machine":
        cap = p.value("runner_feed_cap_xy_mm_min", float("inf"))
        capz = p.value("runner_feed_cap_z_mm_min", float("inf"))
        dial = {str(k): float(v) for k, v in (p.value("spindle_dial_rpm") or {}).items()}
        continuous = not dial and p.kind == "mill"
        top = p.value("spindle_max_rpm")
        if dial and top and float(top) > 0:
            # a router whose spindle tops out below the dial map (a 24,000 rpm VFD spindle on the
            # router template's 30,000 rpm dial): never plan a speed the spindle cannot reach
            under = {k: v for k, v in dial.items() if v <= float(top) * 1.001}
            dial = under or {min(dial, key=lambda k: dial[k]): min(dial.values())}
        if continuous:
            dial = spindle_grid(p)
        return Machine(
            p, float(p.value("stiffness_x_n_per_mm")), float(p.value("stiffness_y_n_per_mm")),
            float(p.value("lost_motion_x_um")), float(p.value("lost_motion_y_um")),
            max(1.0 / float(p.value("steps_per_mm_x")), 1.0 / float(p.value("steps_per_mm_y"))),
            min(float(p.value("max_rate_x_mm_min")), float(p.value("max_rate_y_mm_min")), cap),
            min(float(p.value("max_rate_z_mm_min")), capz),
            min(float(p.value("accel_x_mm_s2")), float(p.value("accel_y_mm_s2"))),
            float(p.value("spindle_power_w", float("inf"))),
            dial, continuous)

    def rpm(self, dial) -> np.ndarray:
        return np.vectorize(lambda d: self.dial_rpm[str(int(d))])(np.asarray(dial))

    def compliance(self, tool_key: str, nx: float = 1.0, ny: float = 0.0) -> float:
        """mm/N along the wall normal (nx, ny): machine axes projected + the tool's own bend."""
        return nx * nx / self.k_x + ny * ny / self.k_y + tool_compliance(self, tool_key).value

    def axis_compliance(self) -> float:
        return max(1.0 / self.k_x, 1.0 / self.k_y)

    def worst_compliance(self, tool_key: str, tool=None) -> float:
        return self.axis_compliance() + tool_compliance(self, tool_key, tool).value

    def lm_residual_um(self, comp: bool) -> float:
        """Size error left by lost motion on the worse axis (comp rounds to whole steps)."""
        out = 0.0
        for lm, key in ((self.lm_x_um, "lost_motion_x_um"), (self.lm_y_um, "lost_motion_y_um")):
            sig = abs_sigma(self.profile, key)
            if comp:
                q = self.step_mm * 1000
                left = abs(lm - round(lm / q) * q)
                out = max(out, math.hypot(left, sig))
            else:
                out = max(out, math.hypot(lm, sig))
        return out

    def grid_um(self) -> float:
        return 500.0 * self.step_mm  # a wall lands within half a step


# A mill's spindle runs at any programmed speed up to its maximum. The sweep samples it on a
# geometric grid from max / SPINDLE_SPAN to max (SPINDLE_STEPS speeds, keyed "1".. like dials, so
# the rest of the model is unchanged); the plan states the S word, nobody turns a dial.
SPINDLE_STEPS = 16
SPINDLE_SPAN = 16.0


def spindle_grid(p: Profile) -> dict:
    """{"1": lowest rpm, ...} for a programmable spindle, from spindle_max_rpm. A mill profile with
    no max rpm cannot be planned, and the error says what to read."""
    top = p.value("spindle_max_rpm")
    if not top or float(top) <= 0:
        from intent.profile import ProfileError
        raise ProfileError(f"profile {p.id}: a mill needs spindle_max_rpm (read it from the control or the spec sheet)")
    top = float(top)
    lo = top / SPINDLE_SPAN
    r = (top / lo) ** (1.0 / (SPINDLE_STEPS - 1))
    return {str(i + 1): float(round(lo * r ** i)) for i in range(SPINDLE_STEPS)}


# With no chatter map on a mill, the worst-case stable full-slot depth from the stiffness, not the
# router's 0.1 mm: the zero-order stability lobe floor scales linearly with modal stiffness
# (edge/EDGE.md, Altintas-Budak: 0.070 mm per N/um for a 1/4 in 3-flute full slot in 6061 at
# damping 0.04, the "worst anywhere" column), here with the axis stiffness standing in for the modal
# one, then the same flutes and Kt ratios onset_table uses to scale a map.
ONSET_MM_PER_N_UM = 0.070
ONSET_REF_FLUTES = 3
ONSET_REF_KT = 750.0
# With no chatter map on a router: the full-slot onset assumed for 6061 with a 3-flute 1/4 in end
# mill, below the Shapeoko 4 XL's measured earliest onset (0.22 mm, 2026-12-19 chatter map). Scaled by
# Kt this gives about 1 mm per pass for a 1/4 in 3-flute in hardwood, Carbide Create's own
# conservative default for its #201 in hardwood (DOC .04 in at 60 in/min, 18k rpm; quoted at
# community.carbide3d.com/t/30858, 2021-02-27; the Shapeoko chart lists .22 in).
ROUTER_ONSET_MM = 0.1


def cantilever_mm_per_n(dia_mm: float, stickout_mm: float) -> float:
    """Tip compliance of a carbide end mill held at stickout_mm: L^3 / (3 E I), core 0.8 D."""
    core = CORE_RATIO * dia_mm
    return stickout_mm ** 3 / (3.0 * CARBIDE_E_N_MM2 * math.pi * core ** 4 / 64.0)


def tool_compliance(m: "Machine", tool_key: str, tool=None) -> "Coeff":
    """The tool's own bend (mm/N) for the assembly as held: a value measured on this assembly
    wins; else a measured profile value; else the profile's estimate scaled to this stick-out;
    else the same cantilever estimate from diameter and stick-out."""
    from cam.tools import TOOLS
    tool = tool if tool is not None else TOOLS.get(tool_key)
    if tool is not None and tool.compliance_mm_per_n is not None:
        return Coeff(float(tool.compliance_mm_per_n), 0.1, "measured", tool.compliance_source or "tool assembly (Learn)")
    dt = m.profile.value("deflection_tool_mm_per_n") or {}
    conf = m.profile.confidence("deflection_tool_mm_per_n")
    L = tool.stickout_mm if tool is not None else None
    if tool_key in dt:
        base = float(dt[tool_key])
        rel = m.profile.rel_sigma("deflection_tool_mm_per_n", tool_key)
        ref = REF_STICKOUT_MM.get(tool_key)
        if conf == "measured" or not L or not ref:
            return Coeff(base, rel, conf, f"deflection_tool_mm_per_n[{tool_key}]")
        return Coeff(base * (L / ref) ** 3, rel, "estimated",
                     f"deflection_tool_mm_per_n[{tool_key}] x (stick-out {L:g} / {ref:g} mm)^3")
    if tool is not None and L and tool.kind == "flat":
        return Coeff(cantilever_mm_per_n(tool.dia, L), 0.5, "estimated",
                     f"cantilever at stick-out {L:g} mm (E 600 GPa, core 0.8 D)")
    return Coeff(float(dt.get("*", 0.0)), 1.0, "default", "no tool compliance known")


def abs_sigma(p: Profile, key: str) -> float:
    """A scalar param's sigma; when none was recorded (a template default), the value itself:
    an unmeasured number is trusted to no better than 100 %, so the plan's margins widen."""
    prm = p.param(key)
    if prm["sigma"] is not None:
        return float(prm["sigma"])
    return abs(float(prm["value"] or 0.0)) if prm["confidence"] == "default" else 0.0


@dataclass(frozen=True)
class Coeff:
    value: float
    rel_sigma: float
    confidence: str
    source: str


def cut_k(m: Machine, mat: Material, tool) -> Coeff:
    """K for material|tool: the profile's, or scaled from 6061 by Kt, or 0.6 Kt z / pi."""
    tab = m.profile.value("cut_force_k_n_per_mm2") or {}
    # the table's confidence is read only where a row of it is used (a plan that used no row does not
    # rest on it: intent.profile reading)
    conf = lambda: m.profile.confidence("cut_force_k_n_per_mm2")  # noqa: E731
    key = f"{mat.key}|{tool.key}"
    if key in tab:
        return Coeff(float(tab[key]), m.profile.rel_sigma("cut_force_k_n_per_mm2", key), conf(),
                     f"cut_force_k_n_per_mm2[{key}]")
    # an uncited material (spec.MATERIALS confidence "default") widens the margin and stays "default"
    guess = getattr(mat, "confidence", "estimated") == "default"
    margin = float(getattr(mat, "margin", 0.0) or 0.0)
    # K is the material's specific force (the profile holds it per tool only because Learn fits it per
    # tool): a tool the profile has no row for takes the same material's row of another tool, so a tool
    # added to the library is not treated as cutting with less force than the stock one (round 2, N4)
    same = first_row(tab, f"{mat.key}|")
    if same is not None:
        return Coeff(float(tab[same]), max(0.3, m.profile.rel_sigma("cut_force_k_n_per_mm2", same)), conf(),
                     f"cut_force_k_n_per_mm2[{same}] (same material, another tool)")
    al = f"6061|{tool.key}"
    if al not in tab:
        al = first_row(tab, "6061|") or al
    if al in tab:
        return Coeff(float(tab[al]) * mat.kt / 750.0,
                     max(0.6, margin, m.profile.rel_sigma("cut_force_k_n_per_mm2", al)),
                     "default" if guess else "estimated",
                     f"cut_force_k_n_per_mm2[{al}] x Kt ratio" + (f" ({mat.key}: Kt not cited)" if guess else ""))
    return Coeff(0.6 * mat.kt * tool.flutes / math.pi, max(0.7, margin), "default", "0.6 Kt z / pi (edge_model)")


def onset_table(m: Machine, mat: Material, tool) -> tuple[dict, str, str]:
    """{dial: full-slot onset mm}, confidence, source."""
    tab = m.profile.value("chatter_onset_ap_mm") or {}
    key = f"{mat.key}|{tool.key}"
    if key in tab:
        return ({str(k): float(v) for k, v in tab[key].items()}, m.profile.confidence("chatter_onset_ap_mm"),
                f"chatter_onset_ap_mm[{key}]")
    for ref_key, ref in tab.items():  # scale another tool's map: fewer flutes, softer material -> deeper
        rmat, rtool = ref_key.split("|")
        from cam.tools import TOOLS
        rt = TOOLS.get(rtool)
        if rt is None:
            continue
        from intent.spec import MATERIALS
        kt_ratio = MATERIALS[rmat].kt / mat.kt if rmat in MATERIALS else 1.0
        held = held_ratio(m, rt, tool)
        s = rt.flutes / tool.flutes * kt_ratio * held
        return ({str(k): float(v) * s for k, v in ref.items()}, "estimated",
                f"chatter_onset_ap_mm[{ref_key}] x {s:.2f} (flutes, Kt"
                + (f", stiffness as held x {held:.2f})" if abs(held - 1.0) > 1e-3 else ")"))
    if m.continuous:
        k_um = min(m.k_x, m.k_y) / 1000.0
        a = ONSET_MM_PER_N_UM * k_um * (ONSET_REF_FLUTES / tool.flutes) * (ONSET_REF_KT / mat.kt)
        return ({d: a for d in m.dial_rpm}, "default",
                f"no chatter map: lobe floor {ONSET_MM_PER_N_UM} mm per N/um x {k_um:g} N/um (stiffness), "
                f"x {ONSET_REF_FLUTES}/{tool.flutes} flutes x Kt {ONSET_REF_KT:g}/{mat.kt:g} (edge/EDGE.md)")
    # a router with no map: ROUTER_ONSET_MM for 6061 with a 3-flute 1/4 in tool, scaled by the same
    # flutes and Kt ratios (zero-order lobe floor ~ 1 / (Kt z)), so a soft material is not held to
    # aluminium's step-down (round 2: 0.08 mm per pass in plywood)
    a = ROUTER_ONSET_MM * (ONSET_REF_FLUTES / tool.flutes) * (ONSET_REF_KT / mat.kt)
    return ({d: a for d in m.dial_rpm}, "default",
            f"no chatter map: {ROUTER_ONSET_MM:g} mm assumed for 6061 with a 3-flute tool, x {ONSET_REF_FLUTES}/"
            f"{tool.flutes} flutes x Kt {ONSET_REF_KT:g}/{mat.kt:g}")


def held_ratio(m: Machine, ref_tool, tool) -> float:
    """How much stiffer (>1) or softer (<1) the tool is as held than the tool a chatter map was made
    with: the lobe floor scales with the stiffness at the tip, 1 / (machine axis + tool bend), so a
    tool held 60 mm out is not given the stub's onset (round 2, N4)."""
    ax = m.axis_compliance()
    try:
        c_ref = tool_compliance(m, ref_tool.key, ref_tool).value
        c_new = tool_compliance(m, tool.key, tool).value
    except (KeyError, TypeError, ValueError):
        return 1.0
    return (ax + c_ref) / max(ax + c_new, 1e-12)


def a_lim(onset_mm, x) -> np.ndarray:
    """Stable depth at immersion x from the full-slot onset."""
    return np.asarray(onset_mm) / np.clip(np.asarray(x, float), X_FLOOR, 1.0)


def chip_factor(x) -> np.ndarray:
    x = np.clip(np.asarray(x, float), 1e-6, 1.0)
    return np.where(x < 0.5, 2.0 * np.sqrt(x * (1.0 - x)), 1.0)


def floor_mm(m: "Machine", comp_lm: bool = True) -> float:
    """The machine floor: the size error the step grid and lost motion leave on a wall, mm."""
    return math.hypot(m.grid_um(), m.lm_residual_um(comp_lm)) / 1000.0


COLLET_CLEAR_MM = 2.0  # kept between the top face and the collet face (nut and collet stay out of the cut)


def reach_mm(tool) -> float:
    """How deep the tool can cut: its flutes, and its stick-out less the collet clearance
    when the library records one (catalog tools without a stick-out: the flutes)."""
    flute = float(tool.flute_len)
    st = getattr(tool, "stickout_mm", None)
    return min(flute, float(st) - COLLET_CLEAR_MM) if st else flute


def reach_why(tool, depth: float) -> str | None:
    """A plain refusal when `depth` is past the tool's reach, else None."""
    r = reach_mm(tool)
    if depth <= r + 1e-9:
        return None
    st = getattr(tool, "stickout_mm", None)
    held = (f"{float(tool.flute_len):g} mm of flute, {float(st):g} mm out of the collet" if st
            else f"{float(tool.flute_len):g} mm of flute")
    return (f"reach: {depth:g} mm deep is past T{tool.key}'s reach of {max(r, 0.0):g} mm ({held}, "
            f"{COLLET_CLEAR_MM:g} mm kept clear of the collet): use a longer tool or a shallower cut")


def runout_mm(tool) -> float:
    """Measured TIR at the tip (tool library), mm; 0 when none was recorded."""
    return float(getattr(tool, "runout_um", 0.0) or 0.0) / 1000.0


# a once-per-revolution mark of height TIR has, as a triangular profile, Ra = Rt / 4
RUNOUT_RA_PER_TIR = 0.25


def runout_ra_um(tool) -> float:
    return RUNOUT_RA_PER_TIR * runout_mm(tool) * 1000.0


def fz_max(tool, mat: Material) -> float:
    return FZ_MAX_PER_D * tool.dia * mat.fz_scale


def side_force(K, ap, fz, x) -> np.ndarray:
    """N: K * ap * h_eff * E(x) = K * ap * fz * x."""
    return np.asarray(K) * np.asarray(ap) * np.asarray(fz) * np.clip(np.asarray(x, float), 0.0, 1.0)


def vc_m_min(tool, rpm) -> np.ndarray:
    return math.pi * tool.dia * np.asarray(rpm) / 1000.0


def feed_limits(m: Machine, mat: Material, tool, K: float, rpm, ap, x, defl_allow_mm=None,
                allowance_mm=None, compliance: float | None = None) -> dict:
    """Feed ceilings (mm/min) by constraint name, broadcast over rpm, ap, x.
    defl_allow_mm: wall drift budget (None = not a wall pass). allowance_mm: roughing
    before a finish pass may push off at most this much."""
    rpm, ap, x = np.broadcast_arrays(np.asarray(rpm, float), np.asarray(ap, float), np.asarray(x, float))
    z = tool.flutes
    c = m.worst_compliance(tool.key) if compliance is None else compliance
    per_fz = rpm * z  # feed per unit fz
    xs = np.clip(x, 1e-6, 1.0)
    lim = {
        # the high flute's chip is the nominal peak chip plus the runout (TIR): fz g(x) + e <= fz_max
        "chip_max": np.maximum(fz_max(tool, mat) - runout_mm(tool), 0.0) / chip_factor(xs) * per_fz,
        "machine_rate": np.full(rpm.shape, m.feed_xy_max),
        "power": m.power_w * 1000.0 * 60.0 / (mat.kt * np.maximum(xs * tool.dia * ap, 1e-9)),
    }
    inf = np.full(rpm.shape, np.inf)
    if defl_allow_mm is not None:
        lim["deflection"] = np.asarray(defl_allow_mm) / (c * K * np.maximum(ap * xs, 1e-12)) * per_fz
    else:
        lim["deflection"] = inf
    if allowance_mm is not None:
        lim["allowance"] = np.asarray(allowance_mm) / (c * K * np.maximum(ap * xs, 1e-12)) * per_fz
    else:
        lim["allowance"] = inf
    return lim


def resolve(lim: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(feed, index of the binding constraint in LIMITS, headroom of the next one: f2/f - 1)."""
    stack = np.stack([np.broadcast_to(lim[k], np.shape(lim["chip_max"])) for k in LIMITS])
    order = np.sort(stack, axis=0)
    f = order[0]
    nxt = order[1] if len(order) > 1 else np.full(f.shape, np.inf)
    return f, np.argmin(stack, axis=0), np.where(np.isfinite(nxt), nxt / np.maximum(f, 1e-9) - 1.0, np.inf)


def min_chip_feed(mat: Material, tool, rpm, x) -> np.ndarray:
    return mat.h_min / chip_factor(x) * np.asarray(rpm) * tool.flutes


def deflection_mm(m: Machine, K: float, tool, rpm, ap, x, feed, compliance=None) -> np.ndarray:
    c = m.worst_compliance(tool.key) if compliance is None else compliance
    fz = np.asarray(feed) / (np.asarray(rpm) * tool.flutes)
    return side_force(K, ap, fz, x) * c


def residual_mm(delta, rel_unc: float, comp: bool) -> np.ndarray:
    """What is left of a wall's predicted drift after the pre-offset (capped at COMP_MAX)."""
    delta = np.asarray(delta, float)
    if not comp:
        return delta
    return np.maximum(delta - np.minimum(delta, COMP_MAX_MM), delta * rel_unc)


def size_error_mm(m: Machine, wall_residual, comp_lm: bool, runout_mm: float = 0.0) -> np.ndarray:
    """Predicted +/- error on a size: both walls' residual drift, RSS with the step grid and lost
    motion, plus the runout (the tool cuts a circle TIR larger: systematic, so added, not RSS)."""
    base = math.hypot(m.grid_um(), m.lm_residual_um(comp_lm)) / 1000.0
    return np.sqrt((2.0 * np.asarray(wall_residual)) ** 2 + base ** 2) + runout_mm


def deflection_budget_mm(m: Machine, tol_mm: float, comp_lm: bool, rel_unc: float, comp: bool,
                         runout_mm: float = 0.0) -> float:
    """Largest predicted wall drift (before pre-offset) that keeps the size within tolerance
    (the runout's share taken out first)."""
    base = math.hypot(m.grid_um(), m.lm_residual_um(comp_lm)) / 1000.0
    tol_mm = tol_mm - runout_mm
    if tol_mm <= base:
        return 0.0
    res = math.sqrt(tol_mm ** 2 - base ** 2) / 2.0
    if not comp:
        return res
    # residual(d) = max(d - min(d, CMAX), d * u) <= res
    return min(res / max(rel_unc, 1e-9), res + COMP_MAX_MM)


def tool_life_min(tool, mat: Material, rpm) -> np.ndarray:
    vc = vc_m_min(tool, rpm)
    return T_REF_MIN * (mat.vc_max / np.maximum(vc, 1e-6)) ** (1.0 / TAYLOR_N)


def suggest(key: str, conf: str, sub: str | None = None) -> str | None:
    return None if conf == "measured" else f"{key} is {conf}: run {learn_test(key, sub)}"
