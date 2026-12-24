"""The feature kinds beyond pocket / bore / slot: profile (cut-out with tabs), face, engrave
(centrelines), vcarve and chamfer. Toolpaths come from cam.ops (profile, pocket, vcarve: the
same code that cut the real nameplates and their tabbed cut-outs) plus one path groove for
engrave / chamfer built from cam.ops' own path primitives.

Two kinds of candidate:
- flat end mills (profile, face, flat engrave) go through optimize's model grid: geometry()
  here gives the path-length stats, walls() whether the feature forms a size wall;
- V-bits (engrave, vcarve, chamfer) have no measured force or chatter model yet, so vee_grid()
  holds the tool library's chart chip per tooth (cam/tools.py, Carbide 3D's 6061 chart at
  dial 1) as rpm changes, caps it at the machine rate, and gates surface speed and the
  rubbing chip. Every such choice says it rests on the chart, not on a measurement.
"""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
from shapely.geometry import LineString, MultiLineString
from shapely.ops import unary_union

from cam import ops as camops
from cam.tools import RAPID_Z, SAFE_Z, TOOLS, Tool
from intent import model as M
from intent.spec import Feature, JobSpec

FLAT_KINDS = ("profile", "face", "engrave")
VEE_KINDS = ("engrave", "vcarve", "chamfer")
NO_WALL = ("face", "engrave", "vcarve", "chamfer")   # no size wall: no deflection budget
VEE_STEP = 0.1                                       # mm: V-carve ring step (cam.ops.vcarve default)
ENGRAVE_TEXT_MAX = 0.12                              # flat engrave of text: groove <= this x cap height


def walls(f: Feature) -> bool:
    return f.kind not in NO_WALL


def depth_for(f: Feature, tool: Tool) -> float:
    """The cut depth: the feature's, or for a chamfer its leg / tan(half angle)."""
    if f.kind == "chamfer":
        return float(f.options["width"]) / tool.vee_k()
    return f.depth


def closed(path) -> bool:
    return len(path) > 2 and math.dist(path[0], path[-1]) < 1e-6


def path_length(paths) -> float:
    """Tool-centre length of one pass: closed paths once round, open ones out and back."""
    tot = 0.0
    for p in paths:
        L = LineString(p).length
        tot += L if closed(p) else 2 * L
    return tot


def geometry(f: Feature, tool: Tool, allowance: float):
    """optimize.Geo for a flat end mill on profile / face / engrave."""
    from intent.optimize import Geo
    r = tool.r
    if allowance:
        return Geo(False, f"{f.kind}: cut to size in one pass (no finish allowance is planned for a {f.kind})",
                   0, 0, 0, 0, None)
    if f.kind == "profile":
        part = f.region()
        inside = f.options.get("side") == "inside"
        g = part.buffer(-r) if inside else part.buffer(r)
        if g.is_empty or g.area < 1e-6:
            return Geo(False, f"{tool.key}: the hole to cut out is narrower than the {tool.dia:.3f} mm tool",
                       0, 0, 0, 0, 1.0)
        L = g.exterior.length if g.geom_type == "Polygon" else sum(q.exterior.length for q in g.geoms)
        return Geo(True, "", L, L, 1.0, 0.0, 1.0)
    if f.kind == "face":
        reach = f.region().buffer(-r)
        if reach.is_empty or reach.area < 1e-3:
            return Geo(False, f"{tool.key}: the face region is narrower than the tool", 0, 0, 0, 0, None)
        inr = 2 * reach.area / max(reach.length, 1e-9)
        return Geo(True, "", reach.area, 0.0, inr, 0.0, None)
    if f.kind == "engrave":
        cap = f.geometry.get("cap_height")
        if cap and tool.dia > ENGRAVE_TEXT_MAX * float(cap):
            return Geo(False, f"{tool.key}: a {tool.dia:.3f} mm groove would merge {float(cap):g} mm letters "
                              f"(over {ENGRAVE_TEXT_MAX:.0%} of the cap height): use a V-bit or a smaller end mill",
                       0, 0, 0, 0, 1.0)
        paths = f.paths()
        L = path_length(paths)
        return Geo(L > 0, "nothing to engrave" if L <= 0 else "", L, 0.0, float(len(paths)), 0.0, 1.0)
    raise ValueError(f"{f.id}: {f.kind} has no flat-tool geometry")


def vee_grid(f: Feature, spec: JobSpec, m: M.Machine, tool: Tool, aps, dials, cols: dict, pin: dict) -> None:
    """Append V-bit candidates (one per dial x pass depth) to optimize's column lists."""
    from intent.optimize import _append_fail
    mat = spec.material
    depth = depth_for(f, tool)
    D, AP = np.meshgrid(dials, aps, indexing="ij")
    D, AP = D.ravel(), AP.ravel()
    X = np.ones(len(D))
    n = len(D)
    why0 = None
    if M.reach_why(tool, depth):
        why0 = M.reach_why(tool, depth)
    elif f.kind == "chamfer" and depth > spec.stock["z"] + 1e-9:
        why0 = f"chamfer: {f.options['width']} mm leg needs {depth:.2f} mm, deeper than the stock"
    lengths, depths = _vee_rings(f, tool, depth)
    if why0 is None and not len(lengths):
        why0 = (f"{f.kind}: nothing to carve with #{tool.key} (every part of the region is narrower than "
                f"{2 * VEE_STEP:.1f} mm)")
    if why0:
        _append_fail(cols, tool.key, D, AP, X, 0.0, why0)
        return
    rpm = m.rpm(D)
    rpm_chart = m.dial_rpm[M.REF_DIAL]
    f_chip = tool.feed * mat.fz_scale * rpm / rpm_chart
    f_cap = np.full(n, m.feed_xy_max)
    f_cut = np.minimum(f_chip, f_cap)
    bind = np.where(f_chip <= f_cap, "chip_chart", "machine_rate").astype(object)
    head = np.maximum(f_chip, f_cap) / np.maximum(f_cut, 1e-9) - 1.0
    pin_feed = pin.get("feed")
    over_pin = np.zeros(n, bool)
    if pin_feed is not None:
        over_pin = pin_feed > f_cut + 1e-9
        f_cut = np.minimum(f_cut, pin_feed)
        bind = np.where(over_pin, bind, "pin").astype(object)
    f_ramp = np.minimum(f_cut, tool.plunge / camops.SLOPE)
    # time: each ring/path is cut at every pass until it reaches its own depth
    passes = np.ceil(depths[None, :] / AP[:, None] - 1e-9)
    cut_len = (lengths[None, :] * passes).sum(1)
    ramp_len = (passes * (camops.VEE_ENTRY_CLEAR + AP[:, None]) / camops.SLOPE).sum(1)
    t_cut = (cut_len / f_cut + ramp_len / f_ramp) * 60.0
    hops = passes.sum(1)
    t_air = hops * (2 * (SAFE_Z + depth) / m.feed_z_max * 60.0 + 1.0)
    total = t_cut + t_air
    d_eff = min(tool.dia, 2 * depth * tool.vee_k())
    vc = math.pi * d_eff * rpm / 1000.0
    chip = f_cut / (rpm * tool.flutes)
    err = np.full(n, float(M.size_error_mm(m, 0.0, spec.lost_motion_comp)))
    wear = t_cut / 60.0 / M.tool_life_min(replace(tool, dia=max(d_eff, 0.1)), mat, rpm)
    fails = [
        (over_pin, "pin: feed over the V-bit's chart ceiling at this dial"),
        (np.full(n, err[0] > f.intent.tolerance_mm), "tolerance: under the machine floor (step grid + lost motion)"),
        (AP > tool.doc + 1e-9, f"pass depth over the library's {tool.doc:g} mm for #{tool.key} "
                               f"(no measured V-bit model to go deeper on)"),
        (chip < mat.h_min, "min chip: the edge would rub at this rpm"),
        (vc > mat.vc_max, f"heat: {mat.key} surface speed over {mat.vc_max:g} m/min"),
        (wear > f.intent.max_tool_wear, "tool wear over the feature's allowance"),
    ]
    ok = np.ones(n, bool)
    why = np.full(n, "", dtype=object)
    for bad, txt in fails:
        why = np.where(ok & bad, txt, why)
        ok &= ~bad
    nan = np.full(n, np.nan)
    for k, v in (("tool", np.full(n, tool.key, dtype=object)), ("dial", D), ("ap", AP), ("x", X),
                 ("allow", np.zeros(n)), ("f_clear", f_cut), ("f_wall", f_cut), ("bind", bind), ("head", head),
                 ("time", total), ("t_cut", t_cut), ("err", err), ("delta", np.zeros(n)), ("wear", wear),
                 ("risk", np.zeros(n)), ("ok", ok), ("why", why), ("ap_f", nan), ("n_f", nan), ("f_ramp", f_ramp)):
        cols[k].append(np.asarray(v))


def _vee_rings(f: Feature, tool: Tool, depth: float) -> tuple[np.ndarray, np.ndarray]:
    """(length, target depth) of every ring / path the V-bit follows."""
    if f.kind == "vcarve":
        rr = camops.vee_rings(f.region(), tool, depth, VEE_STEP)
        return np.array([r.L for _, r in rr]), np.array([d for d, _ in rr])
    paths = f.paths()
    return (np.array([LineString(p).length * (1 if closed(p) else 2) for p in paths]),
            np.full(len(paths), depth))


# ---------------------------------------------------------------- toolpaths

def path_groove(name: str, paths, tool: Tool, depth: float) -> camops.Op:
    """Follow each path at `depth` in passes of tool.doc: ramp down along the path (from just
    above the top face, then from the pass above), run on at depth round a closed path or out
    and back along an open one, so the ramped stretch is cut to depth too. V-bit: the groove
    is 2 depth tan(half angle) wide at the top; flat: the tool's own width."""
    vee = tool.kind == "vee"
    lines = MultiLineString([list(p) for p in paths])
    if vee:
        area = unary_union([LineString(p).buffer(depth * tool.vee_k()) for p in paths])
        op = camops.Op(name, tool, area, depth, meta={"kind": "vcarve"})
    else:
        op = camops.Op(name, tool, lines.buffer(tool.r), depth, meta={"kind": "slot", "line": lines})
    top = camops.VEE_ENTRY_CLEAR if vee else camops.LINK_CLEAR
    p = camops._Path(tool)
    levels = camops._levels(depth, tool.doc)
    for path in paths:
        ring = camops._Ring(path if closed(path) else list(path) + list(path[-2::-1]))
        if ring.L < 1e-6:
            continue
        x, y = ring.at(0.0)
        p.travel(x, y)
        s, zprev = 0.0, top
        for z in levels:
            p.ramp_loop(ring, s, zprev, z)
            s += (zprev - z) / camops.SLOPE
            zprev = z
        p.retract()
    op.moves = p.m
    op.notes.append(f"{len(paths)} path(s), {len(levels)} pass(es) to {depth:.3f} mm, "
                    + (f"groove {2 * depth * tool.vee_k():.2f} mm wide at the top" if vee
                       else f"{tool.dia:.3f} mm wide"))
    return op


def ops_for(f: Feature, c: dict, tool: Tool, spec: JobSpec, release=None) -> list[tuple[camops.Op, str, object]]:
    """[(op, role, wall area)] for the new kinds. Roles: profile (forms the part's wall),
    release (a profile's last pass, which frees the part: run after every other cut),
    face / groove (no wall). release: intent.stack.Release for a through-profile whose
    last release.last_mm is its own pass (an onion skin, or tape / vacuum holding)."""
    depth = depth_for(f, tool)
    if f.kind == "profile":
        o = f.options
        tabs = o["tabs"]
        inside = o["side"] == "inside"
        part = f.region()
        n, th, tw = int(tabs["count"]), float(tabs["height"]), float(tabs["width"])
        removal = part if inside else part.buffer(3 * tool.dia).difference(part)
        if release is None or not 0 < release.last_mm < depth:
            op = camops.profile(f.id, part, tool, depth, tabs=n, tab_h=th, tab_w=tw, inside=inside,
                                climb=bool(o["climb"]))
            return [(op, "profile", removal)]
        last = release.last_mm
        # the rough cut stops `last` short; tabs taller than that start in it, the rest in the final pass
        rn = n if th > last + 1e-6 else 0
        rough = camops.profile(f.id, part, tool, depth - last, tabs=rn, tab_h=th - last, tab_w=tw, inside=inside,
                               climb=bool(o["climb"]))
        fin = camops.profile(f"{f.id} final pass", part, tool, depth, tabs=n, tab_h=th, tab_w=tw, inside=inside,
                             climb=bool(o["climb"]), start=depth - last)
        fin.notes.append(f"final pass: the last {last:g} mm, after every other cut"
                         + (f", at {release.feed_scale:.0%} feed" if release.feed_scale < 1 else ""))
        return [(rough, "profile", removal), (fin, "release", removal)]
    if f.kind == "face":
        op = camops.pocket(f.id, f.region(), tool, depth)
        op.notes.append("face: the tool stays inside the region (no overhang past it)")
        return [(op, "face", f.region())]
    if f.kind == "vcarve":
        return [(camops.vcarve(f.id, f.region(), tool, depth, VEE_STEP), "groove", f.region())]
    if f.kind in ("engrave", "chamfer"):
        paths = f.paths()
        return [(path_groove(f.id, paths, tool, depth), "groove", f.area())]
    raise ValueError(f"{f.id}: no toolpath for kind {f.kind!r}")


def tools_for(f: Feature, spec: JobSpec) -> list[str]:
    """The job's tools that can cut this kind at all."""
    flat = f.kind not in ("vcarve", "chamfer")
    vee = f.kind in VEE_KINDS
    drill = f.kind == "bore"  # a twist drill is one more way to make a hole (intent.drilling)
    return [t for t in spec.tools if (TOOLS[t].kind == "vee" and vee) or (TOOLS[t].kind == "flat" and flat)
            or (TOOLS[t].kind == "drill" and drill)]

