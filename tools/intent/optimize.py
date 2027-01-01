"""The sweep: every (tool x dial x step-down x engagement x strategy) for each feature,
evaluated in the fitted model at once (numpy), then the Pareto frontier over
(time, predicted size error, tool wear), the choice per the feature's priority, and the
single physical test that would most reduce the uncertainty of the chosen plan.

Strategies: "single" (the clearing passes form the wall: the deflection budget applies to
the outer pass) and "rough+finish A" (roughing leaves A mm, then a light full-depth-where-
stable finish pass at ae = A carries the deflection budget).
"""
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass

import numpy as np

from cam.ops import LINK_CLEAR, SLOPE, leaves_core, slot_step_max, tab_step_max
from cam.tools import SAFE_Z, TOOLS
from intent import model as M
from intent.profile import Profile, learn_test
from intent.spec import BALANCED_MARGIN, BALANCED_TIME_CAP, Feature, JobSpec

AP_GRID = (0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.75, 1.0, 1.5, 2.0)
X_GRID = (0.1, 0.15, 0.2, 0.3, 0.4, 0.5)
ALLOWANCES = (0.0, 0.1, 0.2)  # 0 = single strategy
# Where a wall's feed is set by the deflection budget the predicted size error lands on the
# tolerance by construction, so a priority that wants margin also sweeps the wall feed against a
# share of the tolerance: "balanced" its BALANCED_MARGIN, "accuracy" wider steps.
BUDGET_SHARES = {"balanced": (1.0, 1.0 - BALANCED_MARGIN), "accuracy": (1.0, 0.75, 0.5, 0.25)}
SAFEST_BAND = 0.05  # "accuracy": plans within this share of the tolerance of the least error count as equal
# chatter risk = step-down / onset at that immersion; the gate itself is CHATTER_SF (0.8). Balanced
# keeps a quarter of that gate unused (the same BALANCED_MARGIN it keeps on the tolerance), Safest half.
BALANCED_RISK = (1.0 - BALANCED_MARGIN) * M.CHATTER_SF
SAFEST_RISK = 0.5 * M.CHATTER_SF
LOST_AREA_MAX = 0.02          # a tool that leaves more than this share of a pocket uncut is out


@dataclass(frozen=True)
class Geo:
    """Path-length stats of one feature for one tool and allowance."""
    ok: bool
    why: str
    clear_len: float      # mm of clearing path per level (incl. the wall ring)
    wall_len: float       # mm of the outermost (wall) ring per level
    rings: float          # ring entries per level
    finish_len: float     # mm of the finish ring
    x_fixed: float | None  # immersion forced by the geometry (slot, helix) or None


def geometry(f: Feature, tool, allowance: float) -> Geo:
    r = tool.r
    if f.kind in ("profile", "face", "engrave"):
        from intent import kinds
        return kinds.geometry(f, tool, allowance)
    if f.kind == "slot":
        if allowance:
            return Geo(False, "slot: width is the tool, no finish allowance", 0, 0, 0, 0, 1.0)
        L = f.area().length
        return Geo(L > 0, "slot of zero length" if L <= 0 else "", 2 * L, 2 * L, 1, 0.0, 1.0)
    if f.kind == "bore" and not leaves_core(f.geometry["dia"] - 2 * allowance, tool):
        d = f.geometry["dia"]
        dr = d - 2 * allowance
        if dr - tool.dia < 0.2 * tool.dia:
            return Geo(False, f"bore {d:.2f} too small for a helix with {tool.dia:.2f} tool", 0, 0, 0, 0, 1.0)
        c = math.pi * (dr - tool.dia)
        return Geo(True, "", c, c, 1, math.pi * (d - tool.dia) if allowance else 0.0, 1.0)
    area = f.area()
    rough = area.buffer(-allowance) if allowance else area
    reach = rough.buffer(-r)
    if reach.is_empty or reach.area < 1e-3:
        hint = (" (text: make it an engrave or vcarve feature)" if "text" in f.geometry
                else ": use a smaller end mill")
        return Geo(False, f"{tool.key}: every part of the pocket is narrower than the "
                          f"{tool.dia:.3f} mm tool{hint}", 0, 0, 0, 0, None)
    lost = area.difference(area.buffer(-r).buffer(r)).area / max(area.area, 1e-9)
    if lost > LOST_AREA_MAX and not (f.options or {}).get("clears"):
        return Geo(False, f"{tool.key}: leaves {100 * lost:.0f}% of the pocket uncut", 0, 0, 0, 0, None)
    if f.kind == "pocket":
        from intent import kinds
        if why := kinds.gap_refusal(f, tool):
            return Geo(False, why, 0, 0, 0, 0, None)
    perim = reach.length
    inr = 2 * reach.area / max(perim, 1e-9)
    fin = area.buffer(-r).length if allowance else 0.0
    return Geo(True, "", reach.area, perim, inr, fin, None)  # clear_len filled per x below


def _grid_values(grid, pinned: float | None, hi: float | None = None) -> list[float]:
    """The sweep's grid plus a pinned value (so a pin off the grid is still evaluated)."""
    vals = [v for v in grid if hi is None or v <= hi + 1e-9]
    if pinned is not None and (hi is None or pinned <= hi + 1e-9) and not any(abs(v - pinned) < 1e-9 for v in vals):
        vals.append(pinned)
    return sorted(vals)


def _default_onset_ap(onset: dict, conf: str, sf: float) -> tuple[float, ...]:
    """With no chatter map at all (a new machine: onset is the model's assumed default), the
    stable step-down can sit below the grid's smallest; add it (rounded down to 5 um) so the
    sweep still finds the honest, slow, wide-margin plan instead of none. Measured or scaled
    maps keep the grid as it is."""
    if conf != "default" or not onset:
        return ()
    # the gate's own step-down, and the ones Balanced and Safest aim for (BALANCED_RISK, SAFEST_RISK of
    # the onset), so the three priorities have different cuts to choose between even here
    out = []
    for share in (sf, BALANCED_RISK, SAFEST_RISK):
        ap = round(math.floor(min(sf, share) * min(onset.values()) / 0.005) * 0.005, 3)
        if 0.0 < ap < AP_GRID[0] - 1e-9 and ap not in out:
            out.append(ap)
    return tuple(out)


def _feature_grid(f: Feature, spec: JobSpec, m: M.Machine, swap: dict | None = None) -> dict:
    """All candidates for one feature: flat numpy arrays. swap {key: Tool}: evaluate only these
    tools, held as given (the stick-out search asks "what if this tool were shorter")."""
    from intent import kinds
    mat = spec.material
    it = f.intent
    fin = it.finish_class()
    sf = M.CHATTER_SF_FINE if fin == "fine" else M.CHATTER_SF
    dials = np.array(sorted(int(d) for d in m.dial_rpm))
    pin = f.pin or {}
    cols = {k: [] for k in ("tool", "dial", "ap", "x", "allow", "f_clear", "f_wall", "bind", "head", "time",
                            "t_cut", "err", "delta", "wear", "risk", "ok", "why", "ap_f", "n_f", "f_ramp")}
    has_walls = kinds.walls(f)
    for tk in (list(swap) if swap else kinds.tools_for(f, spec)):
        tool = swap[tk] if swap else TOOLS[tk]
        if tool.kind == "drill":
            from intent import drilling
            drilling.drill_grid(f, spec, m, tool, dials, cols, pin)
            continue
        if tool.kind == "vee":
            depth_v = kinds.depth_for(f, tool)
            aps = np.array(_grid_values(AP_GRID, pin.get("ap"), depth_v) or [depth_v])
            kinds.vee_grid(f, spec, m, tool, aps, dials, cols, pin)
            continue
        K = M.cut_k(m, mat, tool)
        onset, onset_conf, _ = M.onset_table(m, mat, tool)
        comp_c = m.worst_compliance(tk, tool)
        ap_extra = _default_onset_ap(onset, onset_conf, sf)
        shares = BUDGET_SHARES.get(it.priority, (1.0,)) if has_walls else (1.0,)
        for A, share in ((a, s) for a in ALLOWANCES for s in shares):
            g = geometry(f, tool, A)
            xs = np.array([g.x_fixed]) if g.x_fixed is not None else np.array(_grid_values(X_GRID, pin.get("ae")))
            aps = np.array(_grid_values(AP_GRID + ap_extra, pin.get("ap"), min(f.depth, tool.flute_len)) or [f.depth])
            D, AP, X = np.meshgrid(dials, aps, xs, indexing="ij")
            D, AP, X = D.ravel(), AP.ravel(), X.ravel()
            n = len(D)
            if not g.ok:
                _append_fail(cols, tk, D, AP, X, A, g.why)
                continue
            rpm = m.rpm(D)
            on = np.array([onset[str(d)] for d in D])
            e_run = M.runout_mm(tool)
            budget = M.deflection_budget_mm(m, it.tolerance_mm * share, spec.lost_motion_comp, K.rel_sigma,
                                            spec.deflection_comp, e_run)
            if share < 1.0 and budget <= 0.0:
                continue  # the margin variant does not exist under the floor; the full-budget rows say why
            # roughing / clearing (non-wall) feed
            lim_c = M.feed_limits(m, mat, tool, K.value, rpm, AP, X, None, A if A else None, comp_c)
            f_clear, b_clear, _ = M.resolve(lim_c)
            # the slot-like moments (ring entries, ramps): full immersion
            lim_s = M.feed_limits(m, mat, tool, K.value, rpm, AP, 1.0, None, None, comp_c)
            f_slot, _, _ = M.resolve(lim_s)
            f_ramp = np.minimum(f_slot, tool.plunge / SLOPE)
            if A:
                x_f = min(1.0, A / tool.dia)
                ap_f = np.minimum(f.depth, sf * M.a_lim(on, x_f))
                n_f = np.ceil(f.depth / np.maximum(ap_f, 1e-6) - 1e-9)
                ap_f = f.depth / n_f
                lim_w = M.feed_limits(m, mat, tool, K.value, rpm, ap_f, x_f, budget, None, comp_c)
                xw, apw = np.full(n, x_f), ap_f
            else:
                ap_f, n_f = np.zeros(n), np.zeros(n)
                lim_w = M.feed_limits(m, mat, tool, K.value, rpm, AP, X, budget, None, comp_c)
                xw, apw = X, AP
            f_wall, b_wall, head = M.resolve(lim_w)
            if not has_walls:  # no size wall (face, engrave): the clearing feed everywhere
                f_wall, b_wall, head = M.resolve(lim_c)
            over_pin = np.zeros(n, bool)
            if pin.get("feed") is not None:  # a pinned feed may be slower than the model allows, never faster
                pf = pin["feed"]
                over_pin = pf > np.minimum(f_clear, f_wall) + 1e-9
                f_clear, f_wall = np.minimum(f_clear, pf), np.minimum(f_wall, pf)
                b_wall = np.where(over_pin, b_wall, M.LIMITS.index("chip_max"))
            # gates
            x_chat = 1.0  # the chatter map is full slot and every clearing op touches full immersion
            chat_lim = sf * M.a_lim(on, x_chat)
            risk = np.maximum(AP / (M.a_lim(on, x_chat)), (apw / M.a_lim(on, xw)) if A else 0)
            fmin_c = M.min_chip_feed(mat, tool, rpm, X)
            fmin_w = M.min_chip_feed(mat, tool, rpm, xw)
            vc = M.vc_m_min(tool, rpm)
            # time
            levels = np.ceil(f.depth / AP - 1e-9)
            accel = m.accel_xy
            if f.kind in ("pocket", "face") or f.kind == "bore" and g.x_fixed is None:  # a wide hole is a round pocket
                clear_len = g.clear_len / (X * tool.dia) + g.wall_len
                rings = np.maximum(1.0, np.ceil(g.rings / (X * tool.dia)))
            elif f.kind == "bore":
                pitch = np.minimum(AP, g.clear_len * SLOPE)
                levels = f.depth / pitch
                clear_len = np.full(n, g.clear_len)
                rings = np.full(n, 1.0) / np.maximum(levels, 1)
            else:
                clear_len, rings = np.full(n, g.clear_len), np.full(n, 1.0)
            ramp_len = (LINK_CLEAR + AP) / SLOPE
            wall_len = g.wall_len if not A else 0.0
            t_level = ((clear_len - wall_len) / f_clear + wall_len / np.maximum(f_wall, 1e-9)
                       + rings * (ramp_len / f_ramp + 4 * (f_clear / 60.0) / accel / 60.0
                                  + 2 * LINK_CLEAR / m.feed_z_max))
            t_cut = levels * t_level * 60.0
            t_fin = (n_f * (g.finish_len / np.maximum(f_wall, 1e-9) + (LINK_CLEAR + ap_f) / SLOPE / f_ramp) * 60.0
                     if A else 0.0)
            t_air = 2 * (SAFE_Z + f.depth) / m.feed_z_max * 60.0 * (levels + n_f)
            total = t_cut + t_fin + t_air
            # predicted error at the wall-forming pass
            delta = M.deflection_mm(m, K.value, tool, rpm, apw, xw, f_wall, comp_c)
            if not has_walls:
                delta = np.zeros(n)
            res = M.residual_mm(delta, K.rel_sigma, spec.deflection_comp)
            err = M.size_error_mm(m, res, spec.lost_motion_comp, e_run if has_walls else 0.0)
            wear = (t_cut + t_fin) / 60.0 / M.tool_life_min(tool, mat, rpm)
            why = np.full(n, "", dtype=object)
            floor_mm = floor = M.floor_mm(m, spec.lost_motion_comp)
            ra_target = it.finish.get("ra_um") if isinstance(it.finish, dict) else None
            ra_run = M.runout_ra_um(tool)
            reach = M.reach_why(tool, f.depth)
            tabs = f.options["tabs"] if f.kind == "profile" else None
            tab_max = (tab_step_max(f.region(), tool, int(tabs["count"]), float(tabs["width"]), f.options["side"] == "inside")
                       if tabs else math.inf)
            slot_max = slot_step_max(f.geometry["a"], f.geometry["b"]) if f.kind == "slot" else math.inf
            fails = [
                (np.full(n, reach is not None), reach or ""),
                (over_pin, "pin: feed over the ceiling the model allows here"),
                (np.full(n, e_run >= M.fz_max(tool, mat) - mat.h_min),
                 f"runout: {e_run * 1000:g} µm TIR leaves no chip between the edge's minimum and the ceiling"),
                (np.full(n, bool(has_walls and e_run > 0 and e_run >= it.tolerance_mm - floor_mm)),
                 f"runout: {e_run * 1000:g} µm TIR uses up the +/-{it.tolerance_mm:g} mm tolerance"),
                (np.full(n, bool(ra_target and ra_run > ra_target)),
                 f"finish: runout leaves Ra ~{ra_run:.1f} µm (TIR / 4), over the Ra {ra_target} µm target"),
                (np.full(n, budget <= 0.0), f"tolerance: under the machine floor (step grid + lost motion = "
                                            f"+/-{floor:.3f} mm)"),
                (AP > tab_max + 1e-9, "tabs: the ramp into each pass does not fit between the tabs at this step-down"),
                (AP > slot_max + 1e-9, "slot: too short for the ramp into a pass at this step-down"),
                (AP > chat_lim + 1e-9, "chatter: step-down past the measured onset"),
                ((A > 0) & (apw > sf * M.a_lim(on, xw) + 1e-9), "chatter: finish pass past onset"),
                (f_clear < fmin_c, "min chip: the edge would rub at this rpm"),
                (f_wall < fmin_w, "min chip / deflection budget: no feed both cuts and holds the wall"),
                (vc > mat.vc_max, f"heat: {mat.key} surface speed over {mat.vc_max:g} m/min"),
                (err > it.tolerance_mm + 1e-12, "tolerance: predicted size error over the tolerance"),
                (wear > it.max_tool_wear, "tool wear over the feature's allowance"),
            ]
            ok = np.ones(n, bool)
            for bad, txt in fails:
                why = np.where(ok & bad, txt, why)
                ok &= ~bad
            bind = np.array([M.LIMITS[i] for i in b_wall], dtype=object)
            if pin.get("feed") is not None:
                bind = np.where(over_pin, bind, "pin").astype(object)
            for k, v in (("tool", np.full(n, tk, dtype=object)), ("dial", D), ("ap", AP), ("x", X),
                         ("allow", np.full(n, A)), ("f_clear", f_clear), ("f_wall", f_wall), ("bind", bind),
                         ("head", head), ("time", total), ("t_cut", t_cut + t_fin), ("err", err),
                         ("delta", delta), ("wear", wear), ("risk", risk), ("ok", ok), ("why", why),
                         ("ap_f", np.broadcast_to(ap_f, (n,))), ("n_f", np.broadcast_to(n_f, (n,))),
                         ("f_ramp", f_ramp)):
                cols[k].append(np.asarray(v))
    return {k: np.concatenate(v) if v else np.array([]) for k, v in cols.items()}


def _append_fail(cols, tk, D, AP, X, A, why):
    n = len(D)
    nan = np.full(n, np.nan)
    for k, v in (("tool", np.full(n, tk, dtype=object)), ("dial", D), ("ap", AP), ("x", X), ("allow", np.full(n, A)),
                 ("f_clear", nan), ("f_wall", nan), ("bind", np.full(n, "", dtype=object)), ("head", nan),
                 ("time", np.full(n, np.inf)), ("t_cut", nan), ("err", np.full(n, np.inf)), ("delta", nan),
                 ("wear", np.full(n, np.inf)), ("risk", nan), ("ok", np.zeros(n, bool)),
                 ("why", np.full(n, why, dtype=object)), ("ap_f", nan), ("n_f", nan), ("f_ramp", nan)):
        cols[k].append(np.asarray(v))


def pareto(obj: np.ndarray) -> np.ndarray:
    """Indices of non-dominated rows of obj (n x k, lower is better).

    A row is only ever dominated by one that sorts before it, and always by one of the front, so each
    block is held against the front so far and itself. Against every row this was n^2: 40 s of a Haas
    plan with a control's eight tools (2026-12-28)."""
    n = len(obj)
    if n == 0:
        return np.array([], int)

    def beaten(rows, by):
        """rows dominated by any row of by, a slice of by at a time (the best rows come first)."""
        out = np.zeros(len(rows), bool)
        for s in range(0, len(by), 256):
            left = np.flatnonzero(~out)
            if not len(left):
                break
            r, q = rows[left][:, None, :], by[None, s:s + 256, :]
            out[left] = ((q <= r).all(-1) & (q < r).any(-1)).any(1)
        return out
    order = np.lexsort(obj.T[::-1])
    front = np.zeros(0, int)
    for s in range(0, n, 512):
        blk = order[s:s + 512]
        blk = blk[~beaten(obj[blk], obj[front])]
        front = np.concatenate([front, blk[~beaten(obj[blk], obj[blk])]])
    idx = np.sort(front)
    _, first = np.unique(np.round(obj[idx], 9), axis=0, return_index=True)  # drop exact duplicates
    return np.sort(idx[first])


def choose(g: dict, priority: str, mask: np.ndarray | None = None, tol: float | None = None) -> int | None:
    """The candidate the priority picks among the feasible ones (and the mask).
    time: fastest; balanced: among plans at most BALANCED_TIME_CAP x the fastest, the fastest
    that leaves >= BALANCED_MARGIN of the tolerance unused AND keeps its step-down at most
    BALANCED_RISK of the chatter onset, else the one with the most margin (when the machine floor
    eats the tolerance, 25 % may cost 4-10x the time); accuracy: within SAFEST_BAND of the tolerance
    of the least predicted error, the fastest whose step-down is at most SAFEST_RISK of the onset,
    else the least chatter risk; tool_life: least wear, then fastest.

    Why the chatter margin (round 2: the three gave one plan on most jobs): with a loose tolerance
    every plan holds the size, so tolerance alone cannot tell Fastest from Balanced or Safest. The
    step-down against the onset is the other real risk (the onset is estimated or assumed on most
    machines), and it is what a machinist means by a gentler cut."""
    ok = g["ok"] & (mask if mask is not None else True)
    idx = np.flatnonzero(ok)
    if not len(idx):
        return None
    t, e, w = g["time"][idx], g["err"][idx], g["wear"][idx]
    risk = np.nan_to_num(np.asarray(g["risk"][idx], float), nan=0.0) if "risk" in g else np.zeros(len(idx))
    if priority == "balanced" and tol is not None:
        near = np.flatnonzero(t <= BALANCED_TIME_CAP * t.min() + 1e-9)
        roomy = near[e[near] <= (1.0 - BALANCED_MARGIN) * tol + 1e-12]
        calm = roomy[risk[roomy] <= BALANCED_RISK + 1e-9]
        for pool in (calm, roomy):
            if len(pool):
                return int(idx[pool[np.lexsort((w[pool], t[pool], e[pool], np.round(t[pool], 1)))[0]]])
        return int(idx[near[np.lexsort((w[near], e[near], t[near], np.round(e[near] * 1e6)))[0]]])
    if priority == "accuracy" and tol is not None:
        # the most margin, but errors a few microns apart are the same to the person (and inside the
        # model's own uncertainty): within SAFEST_BAND of the tolerance of the best, the gentlest cut
        band = np.flatnonzero(e <= e.min() + max(SAFEST_BAND * tol, 1e-3) + 1e-12)
        calm = band[risk[band] <= SAFEST_RISK + 1e-9]
        if len(calm):
            return int(idx[calm[np.lexsort((w[calm], t[calm], e[calm], np.round(t[calm], 1)))[0]]])
        return int(idx[band[np.lexsort((np.round(t[band], 1), np.round(risk[band], 3)))[0]]])
    if priority == "accuracy" or priority == "balanced":
        key = np.lexsort((t, np.round(e * 1e6)))  # best error to the micron, then fastest
    elif priority == "tool_life":
        key = np.lexsort((t, w / w.min() // 0.01 if w.min() > 0 else w))  # least wear to 1 %, then fastest
    else:
        key = np.lexsort((w, t, e, np.round(t, 1)))
    return int(idx[key[0]])


FIXED_AE = ("slot", "bore", "profile", "engrave", "vcarve", "chamfer")


def _undominated(g: dict, i: int, mask, job_tool: str | None) -> bool:
    """Nothing the choice was free to take is at least as good on time, error and wear and better on one.
    With one tool for the whole job, a plan with another tool was not free to take."""
    free = np.flatnonzero(g["ok"] & mask & ((g["tool"] == job_tool) if job_tool else True))
    obj = np.stack([g["time"][free], g["err"][free], g["wear"][free]], 1)
    me = np.array([g["time"][i], g["err"][i], g["wear"][i]])
    return not ((obj <= me + 1e-9).all(1) & (obj < me - 1e-9).any(1)).any()


def pin_mask(f: Feature, g: dict) -> tuple[np.ndarray, str | None]:
    """Rows matching the feature's pins (all rows when none), and a refusal when a pin cannot
    apply to this kind at all."""
    pin = f.pin or {}
    n = len(g["ok"])
    m = np.ones(n, bool)
    if not pin:
        return m, None
    if "ae" in pin and f.kind in FIXED_AE and abs(pin["ae"] - 1.0) > 1e-9:
        return np.zeros(n, bool), (f"pin ae {pin['ae']:g}: a {f.kind} cuts at full immersion (ae = 1.0), "
                                   f"its width is set by the geometry")
    if "tool" in pin:
        m &= g["tool"] == pin["tool"]
    if "dial" in pin:
        m &= g["dial"] == pin["dial"]
    if "ap" in pin:
        m &= np.abs(g["ap"] - pin["ap"]) < 1e-9
    if "ae" in pin and f.kind not in FIXED_AE:
        m &= np.abs(g["x"] - pin["ae"]) < 1e-9
    st = pin.get("strategy")
    if st == "single":
        m &= g["allow"] == 0
    elif st == "rough+finish":
        m &= g["allow"] > 0
    elif st:
        a = float(st.split()[1])
        m &= np.abs(g["allow"] - a) < 1e-9
    if not m.any():
        return m, f"no candidate matches the pins {pin} (tool not usable for a {f.kind}, or dial unknown)"
    return m, None


def row(g: dict, i: int) -> dict:
    out = {}
    for k, v in g.items():
        x = v[i]
        out[k] = x.item() if hasattr(x, "item") else x
    return out


def _offered_tests(p: Profile) -> dict[str, str]:
    """{parameter: Learn test id} for the tests Learn offers this machine (a Haas: only reads, such
    as spindle load during its own programs), so a plan never suggests a test the machine cannot run."""
    out: dict[str, str] = {}
    for t in p.learn_tests():
        for k in (*t.measures, *t.estimates):
            out.setdefault(k, t.id)
    return out


def best_test(spec: JobSpec, m: M.Machine, chosen: list[dict]) -> dict:
    """Which one measurement would shrink the chosen plan's predicted-error uncertainty most."""
    p = m.profile
    terms: dict[str, float] = {}
    mat = spec.material
    for c in chosen:
        if c is None:
            continue
        tool = TOOLS[c["tool"]]
        d2 = (2 * c["delta"] * 1000.0) ** 2  # size drift, um^2
        K = M.cut_k(m, mat, tool)
        terms["cut_force_k_n_per_mm2"] = terms.get("cut_force_k_n_per_mm2", 0) + d2 * K.rel_sigma ** 2
        for key in ("stiffness_x_n_per_mm", "stiffness_y_n_per_mm"):
            terms[key] = terms.get(key, 0) + d2 * (p.rel_sigma(key) ** 2) * 0.5
        terms["deflection_tool_mm_per_n"] = terms.get("deflection_tool_mm_per_n", 0) + d2 * (
            p.rel_sigma("deflection_tool_mm_per_n", c["tool"]) * m.compliance(c["tool"], 0, 0)
            / m.worst_compliance(c["tool"])) ** 2
        if not m.continuous:  # a programmed S word is the speed; only a router's dial is uncertain
            terms["spindle_dial_rpm"] = terms.get("spindle_dial_rpm", 0) + d2 * p.rel_sigma(
                "spindle_dial_rpm", str(int(c["dial"]))) ** 2
        terms["lost_motion_x_um"] = terms.get("lost_motion_x_um", 0) + M.abs_sigma(p, "lost_motion_x_um") ** 2
        _, oconf, _ = M.onset_table(m, mat, tool)
        clipped = int(c["dial"]) in (p.value("mic_clipped_dials") or [])
        if oconf != "measured" or clipped:  # unmeasured stability: weigh the chance of chatter as a size hit
            terms["chatter_onset_ap_mm"] = terms.get("chatter_onset_ap_mm", 0) + (
                c["risk"] * c.get("tol_um", 50.0)) ** 2
    if not terms:
        return {}
    tot = sum(terms.values())
    tool = chosen[0]["tool"] if chosen and chosen[0] else None
    offered = _offered_tests(p) if m.continuous else None
    pick = [k for k in terms if offered is None or k in offered]
    if not pick:  # nothing this machine's Learn offers would measure it: no test to suggest
        key = max(terms, key=terms.get)
        return {"param": key, "test": None, "confidence": p.confidence(key),
                "share_of_variance": round(terms[key] / tot, 3),
                "ranking": sorted(({"param": k, "variance_um2": round(v, 1)} for k, v in terms.items()),
                                  key=lambda r: -r["variance_um2"])}
    key = max(pick, key=terms.get)
    sub = tool if key in ("chatter_onset_ap_mm", "deflection_tool_mm_per_n", "cut_force_k_n_per_mm2") else None
    test = learn_test(key, sub) if offered is None else f"learn:{offered[key]}" + (f":{sub}" if sub else "")
    return {"param": key, "test": test, "confidence": p.confidence(key),
            "share_of_variance": round(terms[key] / tot, 3),
            "ranking": sorted(({"param": k, "variance_um2": round(v, 1)} for k, v in terms.items()),
                              key=lambda r: -r["variance_um2"])}


def sweep(spec: JobSpec, profile: Profile, frontier_max: int = 200, progress=None) -> dict:
    """The Optimize workspace's report. Returns the per-feature frontier and choice, the
    job-level choice (one tool when spec.single_tool), counts, wall time and the next test.
    progress(done, total, stage) is called after each feature's grid (combinations done)."""
    t0 = time.perf_counter()
    m = M.Machine.of(profile)
    grids, done = {}, 0
    nf = len(spec.features)
    for k, f in enumerate(spec.features):
        grids[f.id] = _feature_grid(f, spec, m)
        done += len(grids[f.id]["ok"])
        if progress:
            progress(k + 1, nf, f"sweep {k + 1}/{nf} features, {done:,} combinations")
    tried = int(sum(len(g["ok"]) for g in grids.values()))
    masks, refusals = {}, {}
    for f in spec.features:
        masks[f.id], refusals[f.id] = pin_mask(f, grids[f.id])
    tools = list(spec.tools)
    pick: dict[str, int | None] = {}
    job_tool = None

    def pick_one(f, extra=None):
        mk = masks[f.id] & (extra if extra is not None else True)
        return choose(grids[f.id], f.intent.priority, mk, f.intent.tolerance_mm)

    # one tool for the whole job where it can (a router changes tools by hand and re-zeros Z); a mill
    # with a tool changer writes every tool into one program, so each feature takes its own best tool
    # (round 2: on a Haas, "Fastest" was the single-tool plan, slower than its own fastest outline)
    if spec.single_tool and not m.continuous:
        best = None
        for tk in tools:
            sel = {f.id: pick_one(f, grids[f.id]["tool"] == tk) for f in spec.features}
            if any(v is None for v in sel.values()):
                continue
            tot = sum(grids[fid]["time"][i] for fid, i in sel.items())
            if best is None or tot < best[0]:
                best = (tot, tk, sel)
        if best is not None:
            _, job_tool, pick = best
    if not pick:
        pick = {f.id: pick_one(f) for f in spec.features}
    feats = {}
    chosen_rows = []
    for f in spec.features:
        g = grids[f.id]
        ok = np.flatnonzero(g["ok"])
        obj = np.stack([g["time"][ok], g["err"][ok], g["wear"][ok]], 1) if len(ok) else np.zeros((0, 3))
        front = ok[pareto(obj)] if len(ok) else np.array([], int)
        front = front[np.argsort(g["time"][front])][:frontier_max]
        i = pick.get(f.id)
        ch = row(g, i) if i is not None else None
        if ch is not None:
            ch["tol_um"] = f.intent.tolerance_mm * 1000.0
        chosen_rows.append(ch)
        reasons = {}
        for w in g["why"][~g["ok"]]:
            reasons[w] = reasons.get(w, 0) + 1
        fx = {"tried": int(len(g["ok"])), "feasible": int(g["ok"].sum()),
              "frontier": [_public(row(g, j)) for j in front],
              "chosen": _public(ch) if ch else None,
              "chosen_on_frontier": bool(i is not None and _undominated(g, i, masks[f.id], job_tool)),
              "rejected": dict(sorted(reasons.items(), key=lambda kv: -kv[1])),
              "priority": f.intent.priority, "tolerance_mm": f.intent.tolerance_mm,
              "searched": _searched(g)}
        if ch is not None and ch.get("bind") != "drill_chart" and str(ch["tool"]) in TOOLS:
            fx["speed"] = speed_note(m, spec.material, TOOLS[str(ch["tool"])], ch["dial"])
        fx["cut_direction"] = CUT_DIRECTION
        fx["open_theses"] = list(OPEN_THESES)
        fx["assembly"] = {tk: assembly(m, tk) for tk in dict.fromkeys(str(t) for t in g["tool"]) if tk in TOOLS}
        if not fx["feasible"]:
            from intent import refusal
            fx["refusal"] = refusal.explain(f, spec, g, mill=m.profile.kind == "mill")
            hint = stickout_hint(f, spec, m, g)
            if hint:
                fx["stickout_hint"] = hint
            th = tolerance_hint(f, spec, m, g)
            if th:
                fx["tolerance_hint"] = th
        if f.pin:
            fx["pins"] = dict(f.pin)
            fx["pin"] = _pin_report(f, g, masks[f.id], refusals[f.id], ch)
        feats[f.id] = fx
    rep = {"tried": tried, "wall_s": round(time.perf_counter() - t0, 3), "job_tool": job_tool,
           "features": feats, "next_test": _advice(best_test, spec, m, chosen_rows),
           "feasible": all(c is not None for c in chosen_rows),
           "predicted_time_s": round(float(sum(c["time"] for c in chosen_rows if c)), 1)}
    rep["_chosen"] = {f.id: c for f, c in zip(spec.features, chosen_rows)}
    return rep


def _advice(fn, *args):
    """fn's answer with its profile reads not recorded: the next test to run is advice, and a value
    landing after the plan does not make the program it wrote stale (intent.profile not_reading)."""
    from intent.profile import not_reading
    with not_reading():
        return fn(*args)


def speed_note(m: M.Machine, mat, tool, dial) -> dict:
    """The chosen spindle speed and what set it, from the numbers the sweep used: the top of the
    machine's speeds (spindle_max_rpm on a mill), or below it. rpm_at_vc_max is the speed the
    material's surface-speed ceiling (Material.vc_max and its source) would allow on this tool."""
    rpm = float(m.dial_rpm[str(int(dial))])
    top = max(m.dial_rpm.values())
    vc = float(M.vc_m_min(tool, rpm))
    at_vc = mat.vc_max * 1000.0 / (np.pi * tool.dia)
    capped = "machine" if rpm >= top * 0.999 and at_vc > rpm else "heat" if vc >= mat.vc_max * 0.98 else "search"
    src = mat.source.split("vc_max", 1)[1] if "vc_max" in mat.source else mat.source
    return {"rpm": round(rpm), "machine_max_rpm": round(top), "continuous": m.continuous,
            "vc_m_min": round(vc, 1), "vc_max_m_min": round(mat.vc_max, 1), "rpm_at_vc_max": round(at_vc),
            "tool_dia_mm": tool.dia, "capped_by": capped, "material": mat.key,
            "vc_source": (full := src.lstrip(" ,:").split(";")[0].replace(", fz_scale", "").strip()),
            "vc_source_short": re.split(r" uncoated| row |, row", full.replace(" (Industrial Press 2004)", ""))[0].strip(" ,:")}


def assembly(m: M.Machine, tk: str) -> dict:
    """The tool as held, for why-this-plan: stick-out, holder, runout and where its bend comes from."""
    t = TOOLS[tk]
    c = M.tool_compliance(m, tk)
    return {"stickout_mm": t.stickout_mm, "holder": t.holder or None, "runout_um": float(t.runout_um or 0.0),
            "helix_deg": t.helix_deg, "compliance_mm_per_n": c.value, "compliance_confidence": c.confidence,
            "compliance_source": c.source}


# cam/ops cuts climb with a CW spindle: outside profiles CW, pocket walls and inside rings CCW
CUT_DIRECTION = "climb"
# what the plan assumes and the model cannot yet tell apart: said, not searched
OPEN_THESES = (
    {"id": "cut-direction",
     "text": "Climb or conventional: the cutting model (force = K x chip area) has no direction term, so it "
             "predicts the same force and wall error for both; plans cut climb. Not searched until measured.",
     "test": "cut one wall climb and its twin conventional at the same feed and step-over; measure both walls"},
)

STICKOUT_STEP_MM = 0.5
# a tool held far out bends and chatters (the onset scales with the stiffness as held): shortening helps both
DEFLECTION_WHY = ("tolerance: predicted size error", "min chip / deflection budget", "chatter:")


def stickout_hint(f: Feature, spec: JobSpec, m: M.Machine, g: dict) -> dict | None:
    """A feature no plan holds, refused on deflection or chatter: the longest stick-out (0.5 mm steps, no
    shorter than the flutes) at which some plan holds, per tool held in the library; the first
    tool that has one. Feasibility only grows as the tool shortens, so bisect."""
    from dataclasses import replace
    whys = [str(w) for w in g["why"][~g["ok"]]]
    if not any(w.startswith(DEFLECTION_WHY) for w in whys):
        return None
    for tk in dict.fromkeys(str(t) for t in g["tool"]):
        tool = TOOLS.get(tk)
        if tool is None or tool.kind != "flat" or not tool.stickout_mm:
            continue
        L0 = float(tool.stickout_mm)
        lo = max(tool.flute_len, f.depth + M.COLLET_CLEAR_MM, STICKOUT_STEP_MM)
        held = lambda L: bool(_feature_grid(f, spec, m, {tk: replace(tool, stickout_mm=L)})["ok"].any())  # noqa: E731
        if lo >= L0 or not held(lo):
            continue
        a, b = lo, L0  # held(a), not held(b)
        while b - a > STICKOUT_STEP_MM:
            mid = (a + b) / 2
            a, b = (mid, b) if held(mid) else (a, mid)
        need = math.floor(a / STICKOUT_STEP_MM) * STICKOUT_STEP_MM
        need = max(need, lo)
        return {"tool": tk, "stickout_mm": L0, "needed_mm": round(need, 1),
                "text": f"Set T{tk} {need:g} mm out of the collet instead of {L0:g} mm to hold "
                        f"±{f.intent.tolerance_mm:g} mm (estimated: the bend grows with the stick-out cubed)"}
    return None


TOL_STEP_MM = 0.01
TOL_HINT_MAX_MM = 1.0
TOLERANCE_WHY = ("tolerance:", "min chip / deflection budget", "runout:")


def tolerance_hint(f: Feature, spec: JobSpec, m: M.Machine, g: dict) -> dict | None:
    """A feature no plan holds because its tolerance is too tight for this machine: the
    tightest tolerance (0.01 mm steps, at most 1 mm) at which some plan holds, so "loosen"
    can go straight there. Feasibility only grows as the tolerance opens, so bisect."""
    from dataclasses import replace
    whys = [str(w) for w in g["why"][~g["ok"]]]
    if not any(w.startswith(TOLERANCE_WHY) for w in whys):
        return None
    tol0 = float(f.intent.tolerance_mm)

    def held(t: float) -> bool:
        ff = replace(f, intent=replace(f.intent, tolerance_mm=t))
        return bool(_feature_grid(ff, spec, m)["ok"].any())
    hi = TOL_HINT_MAX_MM
    if tol0 >= hi or not held(hi):
        return None
    lo = tol0  # not held(lo), held(hi)
    while hi - lo > TOL_STEP_MM / 2:
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if held(mid) else (mid, hi)
    need = math.ceil(hi / TOL_STEP_MM - 1e-9) * TOL_STEP_MM
    if not held(need):
        need += TOL_STEP_MM
    need = round(need, 3)
    return {"tolerance_mm": need, "from_mm": tol0,
            "text": f"holds at +/-{need:g} mm on this machine (asked +/-{tol0:g} mm)"}


def _searched(g: dict) -> dict:
    """The axes the sweep crossed for one feature: tools, dials, step-downs, engagements, strategies."""
    n = len(g["ok"])
    if not n:
        return {"tools": [], "dials": 0, "step_downs": 0, "engagements": 0, "strategies": [], "directions": []}
    allow = sorted({float(a) for a in np.asarray(g["allow"]).tolist()})
    return {"tools": sorted({str(t) for t in np.asarray(g["tool"]).tolist()}),
            "dials": int(len(set(np.asarray(g["dial"]).tolist()))),
            "step_downs": int(len(set(np.round(np.asarray(g["ap"], float), 4).tolist()))),
            "engagements": int(len(set(np.round(np.asarray(g["x"], float), 4).tolist()))),
            "strategies": ["single" if not a else f"rough+finish {a:g} mm" for a in allow],
            "directions": [CUT_DIRECTION]}


def _pin_report(f: Feature, g: dict, mask: np.ndarray, refusal: str | None, ch: dict | None) -> dict:
    """What the pins cost against the unpinned choice, or why they are refused."""
    free_i = choose(g, f.intent.priority, None, f.intent.tolerance_mm)
    free = _public(row(g, free_i)) if free_i is not None else None
    out = {"pins": dict(f.pin), "unpinned": free, "honoured": ch is not None}
    if ch is None:
        if refusal:
            out["refused"] = refusal
        else:
            reasons: dict = {}
            for w in g["why"][mask & ~g["ok"]]:
                reasons[w] = reasons.get(w, 0) + 1
            top = sorted(reasons.items(), key=lambda kv: -kv[1])
            out["refused"] = ("the pinned plan breaks " + "; ".join(f"{k} ({v} of {int(mask.sum())})" for k, v in top[:3])
                              if top else "no feasible plan with these pins")
        return out
    if free is not None:
        pc = _public(ch)
        out["cost"] = {"time_s": round(pc["time_s"] - free["time_s"], 1),
                       "pred_error_mm": round(pc["pred_error_mm"] - free["pred_error_mm"], 4),
                       "tool_wear": float(f"{pc['tool_wear'] - free['tool_wear']:.3g}"),
                       "text": (f"pinned: {pc['time_s']:.0f} s, +/-{pc['pred_error_mm']:.3f} mm; unpinned "
                                f"{free['time_s']:.0f} s, +/-{free['pred_error_mm']:.3f} mm")}
    return out


def _public(r: dict | None) -> dict | None:
    if r is None:
        return None
    out = {"tool": r["tool"], "dial": int(r["dial"]), "ap_mm": round(r["ap"], 3), "ae_frac": round(r["x"], 3),
           "strategy": "single" if not r["allow"] else f"rough+finish {r['allow']:g} mm",
           "allowance_mm": r["allow"], "feed_clear": round(r["f_clear"]), "feed_wall": round(r["f_wall"]),
           "binding": r["bind"], "time_s": round(r["time"], 1), "pred_error_mm": round(r["err"], 4),
           "wall_drift_mm": round(r["delta"], 4), "tool_wear": float(f"{r['wear']:.3g}"),
           "chatter_risk": round(r["risk"], 3)}
    if r["bind"] == "drill_chart":  # a drilled hole: ap is the peck (or the whole depth for G81)
        out["strategy"] = "drill"
    if r["allow"]:
        out["finish_ap_mm"] = round(r["ap_f"], 3)
        out["finish_passes"] = int(r["n_f"])
    # send these back as the feature's "pin" to make this point the feature's plan
    out["pins"] = {"tool": out["tool"], "dial": out["dial"], "ap": float(r["ap"]), "ae": float(r["x"]),
                   "strategy": "single" if not r["allow"] else f"rough+finish {r['allow']:g} mm"}
    return out
