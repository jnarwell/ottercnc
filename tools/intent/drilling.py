"""Drilling a hole instead of milling it: which holes a drill may make, its speed and feed, the
spot drill before it, and the canned cycle a mill runs it with.

The choice between a drill and a helix-milled bore is made by the sweep like any other: a drill
in the job's tools is one more candidate for a bore, with its own time and its own size band,
and it is offered only where it can make the hole:

- the hole goes through the part (a drill leaves a cone at the bottom of a blind hole, where the
  part has a flat floor: a blind hole stays milled);
- the drilled size holds the tolerance: a twist drill cuts 0 to DRILL_OVER_MM over its own
  diameter (the owner's figure for the class, 2026-12-23), so the band [d, d + DRILL_OVER_MM]
  must sit inside the hole's +/- tolerance. A tighter hole stays helix-milled (no drill-then-
  ream or drill-then-mill yet);
- the drill reaches (flute length and stick-out, model.reach_why), its point stays in material
  that is cut away or in the open under the part, and the drill maker's chart has a row for the
  material;
- the spindle turns it no faster than the chart's speed (a router's slowest speed is over the
  chart for every drill above about 2 mm, so a router keeps helix-milling those holes).

Speeds and feeds are the drill maker's chart, not a model:

  JOBBER  Haas Tooling, "Cobalt Jobber Drill Sets Feeds and Speeds" (HaasTooling.com, 2 pages,
          read 2026-12-23): SFM per ISO material row and feed per rev by drill diameter, 1 to
          13 mm. OtterCNC starts at the LOW end of each feed range (the chart says start there).
  SPOT    Haas Tooling, "03-2222 to 03-2231 Carbide Speeds and Feeds, 142 Deg Spot Drills"
          (haascnc.com, read 2026-12-23): SFM and feed per rev by spot drill diameter, 2 to 20 mm.

A carbide twist drill is run on the cobalt chart (slower than carbide allows: no carbide chart
for aluminium was read); an HSS or cobalt spot drill on the jobber chart.

Spot drill: used when the job has one whose point angle is at least the drill's ("the spot drill
should have a slightly larger point angle than the drill used ... If the angle of the spot hole
is smaller than the drill point angle, then the drill can be damaged": ISCAR Drilling Handbook
p. 188). OtterCNC spots to a cone as wide as the drill (or the spot drill, if narrower), so the
drill's point is seated in it and the spot leaves no chamfer: OtterCNC's choice, no source gives
a spot diameter.

Cycle (depth = the hole's full-diameter depth L, drill diameter D):
  L <= 2 D                       G81  (CNCCookbook, canned drilling cycles: G81 "Hole Depths <= 3
                                       Diameters")
  2 D < L <= 3 D, aluminium      G73  high-speed peck: Haas Tooling, "High Speed Peck Drilling":
                                       in gummy materials it is "more difficult and sometimes
                                       impossible to break the chip ... especially when drilling
                                       depth exceeds two-times (2X) the drill diameter" (quoted from
                                       the page's search listing: the page refuses automated reads)
  2 D < L <= 3 D, anything else  G81
  L > 3 D                        G83  full-retract peck (past CNCCookbook's G81 limit; "most tooling
                                       manufacturers will suggest you start when the hole is 4
                                       diameters deep", so 3 D is the cautious side)
  Q (peck) = PECK_D x D: OtterCNC's choice, no source gives one (Haas's aluminium G73 starting
  point is a first peck of 2 D, so 1 D is the cautious side).
  R = the clearance plane every other cut travels at (cam.tools.SAFE_Z, 3 mm over the stock top;
  "R will always be a little above material top": CNCCookbook).
  G99 (back to R between holes) unless clamps or screws stand by the stock: then G98 (back to the
  initial plane), "in case there are obstacles between the holes such as clamps" (CNCCookbook).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

from cam import ops as camops
from cam.tools import RAPID_XY, RAPID_Z, SAFE_Z, TOOLS, Tool

DRILL_KINDS = ("drill", "spot")
DRILL_OVER_MM = 0.05        # a drilled hole: 0 to +0.05 mm over the drill (the owner's class figure)
PECK_D = 1.0                # Q = this x the drill diameter (OtterCNC's choice, see above)
G81_MAX_D = 2.0             # up to this depth / diameter: plain drilling
PECK_MIN_D = 3.0            # past this: G83 full-retract peck
RETRACT_CLEAR_MM = 0.5      # the expanded peck (router program): back into the cleared hole to this
                            # far above the last depth, the way a control's Setting 22 does (OtterCNC's
                            # figure for the expansion; a Haas uses its own setting)
DEFAULT_POINT_DEG = 118.0   # a twist drill whose point angle was not recorded: the common jobber point
GUMMY = ("Aluminium",)      # material groups whose chips string: G73 past 2 D

JOBBER_SRC = ("Haas Tooling, 'Cobalt Jobber Drill Sets Feeds and Speeds' (HaasTooling.com, read 2026-12-23): "
              "SFM by ISO row, feed per rev by diameter; OtterCNC uses the low end of each range")
SPOT_SRC = ("Haas Tooling, '03-2222 to 03-2231 Carbide Speeds and Feeds, 142 Deg Spot Drills' (haascnc.com, "
            "read 2026-12-23): SFM by ISO row, feed per rev by spot diameter; the low end of each range")
ISCAR_SPOT = ("ISCAR Drilling Handbook p.188: the spot drill should have a slightly larger point angle than the "
              "drill; a smaller one can damage the drill")
CYCLE_SRC = ("G81 to 2 D; G73 past 2 D in aluminium (Haas Tooling, High Speed Peck Drilling: chips stop breaking past "
             "2 D); G83 past 3 D (CNCCookbook: G81 to 3 D); Q = 1 D (OtterCNC's choice)")

# feed per rev (inch), low and high, by the chart's drill diameter (mm). Each table is one feed column
# set of the chart; rows share them as the chart does.
_JOBBER_D = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13)
_JOBBER_FEEDS = {
    "al": ((.002, .0035), (.002, .0035), (.0028, .0043), (.0047, .0063), (.0047, .0071), (.0047, .0071),
           (.0055, .0079), (.0055, .0079), (.0063, .0087), (.0063, .0087), (.0087, .011), (.0087, .011),
           (.0087, .011)),
    "a": ((.0016, .0031), (.0016, .0031), (.0024, .0039), (.0031, .0047), (.0047, .0063), (.0047, .0063),
          (.0047, .0071), (.0047, .0071), (.0063, .0087), (.0063, .0087), (.0071, .0094), (.0071, .0094),
          (.0071, .0094)),
    "b": ((.0008, .002), (.0008, .002), (.0008, .0024), (.0016, .0031), (.0016, .0039), (.0016, .0039),
          (.0024, .0047), (.0024, .0047), (.0031, .0055), (.0031, .0055), (.0047, .0071), (.0047, .0071),
          (.0047, .0071)),
    "ti": ((.0008, .002), (.0008, .002), (.0008, .0024), (.0016, .0031), (.002, .0035), (.002, .0035),
           (.0024, .0039), (.0024, .0039), (.0028, .0051), (.0028, .0051), (.0031, .0055), (.0031, .0055),
           (.0031, .0055)),
}
# material -> (ISO row, SFM, feed table)
_JOBBER_ROWS = {
    **{k: ("N22 aluminium wrought, hardened", 214, "al") for k in ("6061", "6082", "7075", "2024")},
    "5052": ("N21 aluminium wrought, not curable", 214, "al"),
    "mic-6": ("N23 aluminium cast, <= 12% Si", 165, "al"),
    "12l14 steel": ("P1 ~0.15% C annealed", 132, "a"),
    "1018 steel": ("P1 ~0.15% C annealed", 132, "a"),
    "1045 steel": ("P2 ~0.45% C annealed", 115, "a"),
    "4140 annealed": ("P6 low alloy annealed", 115, "a"),
    "4140 prehard": ("P8 low alloy quenched and tempered, 300 HB", 99, "b"),
    **{k: ("P10 high alloy / tool steel annealed", 66, "a") for k in ("a2 annealed", "d2 annealed", "o1 annealed")},
    **{k: ("M14 stainless austenitic", 49, "b") for k in ("303 stainless", "304 stainless", "316 stainless")},
    "grey cast iron": ("K15 grey cast iron, pearlitic / ferritic", 132, "a"),
    "ti-6al-4v": ("S36 titanium", 66, "ti"),
    **{k: ("N29 plastic, duroplastic", 99, "a") for k in ("acrylic", "hdpe", "delrin", "ptfe", "fr4")},
}
_SPOT_D = (2.0, 3.0, 4.0, 6.0, 8.0, 9.525, 12.0, 15.875, 19.05)
_SPOT_FEEDS = {
    "al": ((.0016, .0024), (.0024, .0035), (.0031, .0043), (.0039, .0051), (.0047, .0059), (.0059, .0075),
           (.0071, .0091), (.0083, .0106), (.0098, .0122)),
    "pa": ((.0008, .0016), (.0016, .0024), (.002, .0031), (.0028, .0039), (.0031, .0047), (.0035, .0055),
           (.0043, .0067), (.0051, .0075), (.0059, .0083)),
    "pb": ((.0004, .0012), (.0012, .002), (.0016, .0028), (.002, .0031), (.0028, .0039), (.0031, .0047),
           (.0035, .0055), (.0043, .0067), (.0051, .0075)),
}
_SPOT_ROWS = {
    **{k: ("N22 aluminium wrought, hardened", 428, "al") for k in ("6061", "6082", "7075", "2024")},
    "5052": ("N21 aluminium wrought, not curable", 543, "al"),
    "mic-6": ("N23 aluminium cast, <= 12% Si", 362, "al"),
    "12l14 steel": ("P1 non-alloy steel 125 HB", 247, "pa"),
    "1018 steel": ("P1 non-alloy steel 125 HB", 247, "pa"),
    "1045 steel": ("P2 non-alloy steel 190 HB", 230, "pa"),
    "4140 annealed": ("P6 low alloy steel 180 HB", 230, "pa"),
}
CHARTS = {
    "jobber": {"name": "Haas Tooling cobalt jobber drill chart", "source": JOBBER_SRC, "d": _JOBBER_D,
               "feeds": _JOBBER_FEEDS, "rows": _JOBBER_ROWS},
    "spot": {"name": "Haas Tooling 142 deg carbide spot drill chart", "source": SPOT_SRC, "d": _SPOT_D,
             "feeds": _SPOT_FEEDS, "rows": _SPOT_ROWS},
}


def is_drill(tool) -> bool:
    return getattr(tool, "kind", "") in DRILL_KINDS


def point_deg(tool: Tool) -> float:
    return float(tool.angle or (DEFAULT_POINT_DEG if tool.kind == "drill" else 0.0)) or DEFAULT_POINT_DEG


def point_len(dia: float, angle_deg: float) -> float:
    """Depth of a point of this included angle at this diameter, mm."""
    return (dia / 2.0) / math.tan(math.radians(angle_deg / 2.0))


def chart_for(tool: Tool) -> str:
    return "spot" if tool.kind == "spot" and (tool.tool_material or "carbide") == "carbide" else "jobber"


@dataclass(frozen=True)
class Speeds:
    rpm: float = 0.0
    dial: int = 0
    feed: float = 0.0          # mm/min
    fpr_mm: float = 0.0        # mm/rev
    chart_rpm: float = 0.0
    sfm: float = 0.0
    row: str = ""
    chart: str = ""
    why: str = ""              # set when the tool cannot drill this material on this machine

    @property
    def source(self) -> str:
        return CHARTS[self.chart]["source"] if self.chart else ""


def speeds(tool: Tool, material: str, m) -> Speeds:
    """The chart's speed and feed for this drill in this material, on this machine's spindle."""
    ck = chart_for(tool)
    ch = CHARTS[ck]
    row = ch["rows"].get(material)
    if row is None:
        return Speeds(chart=ck, why=f"no drill data: the {ch['name']} has no row for {material}")
    name, sfm, table = row
    d = float(tool.dia)
    ds = ch["d"]
    if d < ds[0] - 1e-9 or d > ds[-1] + 0.5:
        return Speeds(chart=ck, why=f"no drill data: {d:g} mm is outside the {ch['name']}'s {ds[0]:g} to "
                                     f"{ds[-1]:g} mm")
    i = max(k for k, x in enumerate(ds) if x <= d + 1e-9)  # the next listed size down: its lower feed
    fpr_in = ch["feeds"][table][i][0]
    chart_rpm = sfm * 12.0 / (math.pi * d / 25.4)
    rpms = {int(k): float(v) for k, v in m.dial_rpm.items()}
    if m.continuous:
        top = max(rpms.values())
        rpm = min(chart_rpm, top)
        dial = min(rpms, key=lambda k: abs(rpms[k] - rpm))
    else:
        slow = {k: v for k, v in rpms.items() if v <= chart_rpm * (1 + 1e-6)}
        if not slow:
            lo = min(rpms.values())
            return Speeds(chart=ck, chart_rpm=chart_rpm, sfm=sfm, row=name,
                          why=(f"spindle: the slowest speed here is {lo:.0f} rpm, over the {ch['name']}'s "
                               f"{chart_rpm:.0f} rpm for a {d:g} mm drill in {material} (it would burn the drill)"))
        dial = max(slow, key=lambda k: slow[k])
        rpm = slow[dial]
    fpr = fpr_in * 25.4
    feed = min(fpr * rpm, float(m.feed_z_max))
    return Speeds(rpm=round(rpm), dial=int(dial), feed=feed, fpr_mm=fpr, chart_rpm=chart_rpm, sfm=sfm, row=name,
                  chart=ck)


def through_part(f, stock: dict) -> bool:
    """The hole reaches the part's bottom (the stock's, less any stock left under the part)."""
    z = float(stock["z"]) - float(stock.get("bottom") or 0.0)
    return f.depth >= z - 1e-6


def cycle_for(depth: float, dia: float, group: str | None) -> tuple[str, float | None]:
    r = depth / dia
    if r > PECK_MIN_D + 1e-9:
        return "G83", round(PECK_D * dia, 4)
    if r > G81_MAX_D + 1e-9 and group in GUMMY:
        return "G73", round(PECK_D * dia, 4)
    return "G81", None


def retract_for(stack) -> str:
    """G98 when something stands by the stock (clamps, screws), else G99: back to R."""
    if stack is not None and (stack.hold in ("clamps", "screws") or stack.around):
        return "initial"
    return "r"


def spot_for(drill: Tool, spec, m) -> tuple[str, float] | None:
    """(spot drill key, cone diameter) for this drill, or None when the job has no spot drill
    that suits it: point angle at least the drill's (ISCAR_SPOT), chart data for the material.
    The narrowest that is as wide as the drill, else the widest."""
    ang = point_deg(drill)
    ok = []
    for k in spec.tools:
        t = TOOLS.get(k)
        if t is None or t.kind != "spot" or float(t.angle or 0) + 1e-9 < ang:
            continue
        if speeds(t, spec.stock["material"], m).why:
            continue
        ok.append(t)
    if not ok:
        return None
    wide = [t for t in ok if t.dia >= drill.dia - 1e-9]
    t = min(wide, key=lambda q: q.dia) if wide else max(ok, key=lambda q: q.dia)
    return t.key, min(drill.dia, t.dia)


@dataclass(frozen=True)
class Cycle:
    """One hole's canned cycle, mm, work coordinates (the post writes it; the router program
    carries it expanded)."""
    cycle: str
    x: float
    y: float
    z: float          # the point's bottom (negative)
    r: float
    feed: float       # mm/min
    peck: float | None
    retract: str      # "r" (G99) | "initial" (G98)

    def to_dict(self) -> dict:
        return {"cycle": self.cycle, "x": round(self.x, 4), "y": round(self.y, 4), "z": round(self.z, 4),
                "r": round(self.r, 4), "feed": round(self.feed, 3), "peck": self.peck, "retract": self.retract}


def expand(c: Cycle, start=None, clear: float = SAFE_Z) -> list[tuple[float, float, float, float]]:
    """The cycle as straight moves (x, y, z, feed) the way a control runs it: rapid to the hole
    at the clearance plane, feed from R, pecks with rapid retracts; rapids carry the rapid feeds
    (G1 only, the router subset). Ends at R (G99) or the clearance plane (G98)."""
    x, y = c.x, c.y
    out = []
    if start is None or abs(start[0] - x) > 1e-9 or abs(start[1] - y) > 1e-9:
        out.append((x, y, max(clear, c.r), RAPID_XY))
    if c.r < clear - 1e-9:
        out.append((x, y, c.r, RAPID_Z))
    if c.cycle == "G81" or not c.peck:
        out.append((x, y, c.z, c.feed))
    else:
        at = 0.0
        levels = []
        while at > c.z + 1e-9:
            at = max(c.z, at - c.peck)
            levels.append(at)
        prev = None
        for zp in levels:
            if prev is not None:
                if c.cycle == "G83":
                    out.append((x, y, prev + RETRACT_CLEAR_MM, RAPID_Z))   # back into the cleared hole
                else:
                    out.append((x, y, prev + RETRACT_CLEAR_MM, RAPID_Z))   # G73: a short back-off
            out.append((x, y, zp, c.feed))
            if c.cycle == "G83" and zp > c.z + 1e-9:
                out.append((x, y, c.r, RAPID_Z))
            prev = zp
    out.append((x, y, c.r if c.retract == "r" else max(clear, c.r), RAPID_Z))
    return [(round(a, 4), round(b, 4), round(z, 4), f) for a, b, z, f in out]


def hole_op(name: str, f, tool: Tool, c: Cycle, kind: str) -> camops.Op:
    from shapely.geometry import Point
    g = f.geometry
    op = camops.Op(name, tool, Point(g["cx"], g["cy"]).buffer(g["dia"] / 2, quad_segs=64), -c.z,
                   meta={"kind": "drill", "cycle": c, "role": kind})
    op.moves = expand(c)
    op.notes.append(f"{kind}: {c.cycle}" + (f" Q{c.peck:.3f}" if c.peck else "") + f" to Z{c.z:.3f}, R{c.r:.3f}")
    return op


def plan_hole(f, tool: Tool, spec, m) -> dict:
    """What drilling this hole with this drill takes: the cycle, the spot before it and their
    speeds, the time; "why" set when it cannot (the candidate's refusal). Pure: the sweep and the
    solve call it alike and get the same plan."""
    from intent import model as M
    sp = speeds(tool, spec.stock["material"], m)
    g = f.geometry
    nom, tol = float(g["dia"]), float(f.intent.tolerance_mm)
    ang = point_deg(tool)
    tip = f.depth + point_len(tool.dia, ang)
    group = spec.material.group
    cyc, q = cycle_for(f.depth, tool.dia, group)
    out = {"speeds": sp, "tip": tip, "cycle": cyc, "peck": q, "point_deg": ang, "why": ""}
    lo, hi = tool.dia, tool.dia + DRILL_OVER_MM + M.runout_mm(tool)
    out["band"] = (lo, hi)
    out["err"] = max(abs(lo - nom), abs(hi - nom))
    st = spec.stack
    zs = float(spec.stock["z"])
    below = tip - zs
    open_under = st is not None and st.under in ("parallels", "open")
    why = ""
    if tool.kind != "drill":
        why = "a spot drill only starts a hole"
    elif sp.why:
        why = sp.why
    elif not through_part(f, spec.stock):
        why = ("blind hole: a drill leaves a cone where the part has a flat floor, so it is milled (helix)")
    elif M.reach_why(tool, tip):
        why = M.reach_why(tool, tip)
    elif below > 1e-6 and not open_under:
        why = (f"the drill's point would go {below:.2f} mm below the stock into "
               f"{'what is under it' if st is not None else 'the spoilboard'}: the hole is milled")
    elif out["err"] > tol + 1e-12:
        why = (f"tolerance: a {tool.dia:g} mm drill makes {lo:.3f} to {hi:.3f} mm (0 to +{DRILL_OVER_MM:g} mm "
               f"over the drill), outside {nom:g} ±{tol:g} mm")
    out["why"] = why
    if why:
        return out
    c = Cycle(cyc, g["cx"], g["cy"], -tip, SAFE_Z, sp.feed, q, retract_for(st))
    out["cyc"] = c
    out["time_s"] = _time(expand(c), m)
    spot = spot_for(tool, spec, m)
    if spot is not None:
        sk, cone = spot
        stool = TOOLS[sk]
        ssp = speeds(stool, spec.stock["material"], m)
        sdep = point_len(cone, float(stool.angle))
        sc = Cycle("G81", g["cx"], g["cy"], -sdep, SAFE_Z, ssp.feed, None, retract_for(st))
        out.update(spot=sk, spot_speeds=ssp, spot_cyc=sc, spot_cone=cone)
        out["time_s"] += _time(expand(sc), m)
    return out


def _time(moves, m) -> float:
    t, prev = 0.0, None
    for mv in moves:
        if prev is not None:
            L = math.dist(prev[:3], mv[:3])
            vz = mv[3] if mv[3] not in (RAPID_XY, RAPID_Z) else (m.feed_z_max if abs(mv[2] - prev[2]) > 1e-9
                                                                  else m.feed_xy_max)
            t += L / max(vz, 1e-6) * 60.0
        prev = mv
    return t


def drill_grid(f, spec, m, tool: Tool, dials, cols: dict, pin: dict) -> None:
    """Append one drilling candidate for this drill to optimize's column lists."""
    from intent import model as M
    p = plan_hole(f, tool, spec, m)
    sp = p["speeds"]
    feed = float(sp.feed or 0.0)
    over_pin = False
    if pin.get("feed") is not None and not p["why"]:
        over_pin = pin["feed"] < feed - 1e-9
    why = p["why"] or ("pin: a drill runs at its chart feed" if over_pin else "")
    if pin.get("dial") is not None and not why and int(pin["dial"]) != sp.dial:
        why = "pin: a drill runs at its chart speed"
    ok = not why
    t = float(p.get("time_s") or np.nan)
    wear = (t / 60.0 / float(M.tool_life_min(tool, spec.material, sp.rpm))) if ok and sp.rpm else np.nan
    vals = {"tool": tool.key, "dial": sp.dial or int(min(int(d) for d in dials)), "ap": p["peck"] or p["tip"],
            "x": 1.0, "allow": 0.0, "f_clear": feed, "f_wall": feed, "bind": "drill_chart",
            "head": np.inf, "time": t if ok else np.nan, "t_cut": t if ok else np.nan, "err": p["err"],
            "delta": 0.0, "wear": wear, "risk": 0.0, "ok": ok, "why": why, "ap_f": np.nan, "n_f": np.nan,
            "f_ramp": feed}
    for k, v in vals.items():
        cols[k].append(np.asarray([v], dtype=object if k in ("tool", "bind", "why") else None))


def chosen_words(f, c: dict, spec, m) -> dict:
    """The extra fields a drilled hole's chosen row carries (the UI and the post read them)."""
    tool = TOOLS[c["tool"]]
    p = plan_hole(f, tool, spec, m)
    sp = p["speeds"]
    out = {"cycle": p["cycle"], "peck_mm": p["peck"], "tip_depth_mm": round(p["tip"], 4), "rpm": sp.rpm,
           "feed_mm_min": round(sp.feed, 1), "feed_per_rev_mm": round(sp.fpr_mm, 4), "chart": CHARTS[sp.chart]["name"],
           "chart_row": sp.row, "chart_sfm": sp.sfm, "source": sp.source, "cycle_source": CYCLE_SRC,
           "drilled_mm": [round(v, 4) for v in p["band"]], "spot": p.get("spot")}
    if p.get("spot"):
        ss = p["spot_speeds"]
        out.update(spot_rpm=ss.rpm, spot_feed_mm_min=round(ss.feed, 1), spot_cone_mm=round(p["spot_cone"], 3),
                   spot_source=f"{ss.source}; angle rule: {ISCAR_SPOT}")
    else:
        out["spot_note"] = ("no spot drill in the job whose point angle is at least the drill's "
                            f"{p['point_deg']:g} deg: drilled without a spot")
    return out


def ops_for(f, c: dict, tool: Tool, spec, m) -> list:
    """[(op, role, area, tool key, Speeds)] for one drilled hole: the spot (when there is one)
    and the drill."""
    p = plan_hole(f, tool, spec, m)
    if p["why"]:
        raise ValueError(p["why"])
    out = []
    if p.get("spot"):
        st = TOOLS[p["spot"]]
        ss = p["spot_speeds"]
        stool = replace(st, feed=float(round(ss.feed, 1)), plunge=float(round(ss.feed, 1)))
        out.append((hole_op(f"{f.id} spot", f, stool, p["spot_cyc"], "spot"), "spot", f.area(), st.key, ss))
    sp = p["speeds"]
    dt = replace(tool, feed=float(round(sp.feed, 1)), plunge=float(round(sp.feed, 1)))
    out.append((hole_op(f"{f.id} drill", f, dt, p["cyc"], "drill"), "drill", f.area(), tool.key, sp))
    return out
