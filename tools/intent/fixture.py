"""Workholding for the setups after the first: OtterCNC designs the part that holds the part.

A part read from a STEP file in several setups (studioapi/stepimport.py) carries, on every setup
after the first, "held": the part as it is after the setups before it (its footprint over the
bottom band, its height, the through holes already cut along this setup's Z). For each of those
setups design() makes:

  * a mill (a Haas): soft jaws. A pair of machinable jaw blanks, clamped in the vise on a spacer,
    with a pocket of the held footprint cut across both, GRIP deep. The part sits on a ledge of
    each jaw (the ledges are the stack's parallels) and stands above the jaws;
    The blanks are aluminium (Haas 05-0029) unless the person picks soft steel (Haas 05-0026);
  * a router: a fixture plate with a pocket of the footprint, GRIP deep, held one of three ways
    (the setup's "fixture_pick", else the first that applies):
      screws: at least two through holes already cut along this Z are clearance holes for a metric
              screw; the plate is aluminium with tapped holes under them;
      clamps: two Mitee-Bite Pitbull clamps in slots at the part's right and back faces push it
              into the pocket's front-left corner (aluminium plate, tapped M6);
      tape:   an MDF plate, the part taped into the pocket.

The fixture is a setup of its own (role "fixture", serves <setup id>), a job spec like any part:
it is planned with solve() and cut before the setup it serves. The setup it serves gets the
fixture as its stack (stack.fixture: the jaws or plate around the part, which no cut enters; the
ledges as parallels; screw heads as "around"), so its plan is checked against it.

Every number is in NUMBERS with its source, or is OtterCNC's own choice with the reason. When the
machine cannot hold what the setup needs, the setup gets fixture.refused with the reason and no
fixture is made.

Size and position are separate. A feature's size tolerance (intent.tolerance_mm) is what the
planner holds; its position tolerance (intent.position_mm) is how far it may land from where it
should be relative to the faces this setup is held by. The fixture serves position:
  clearance = the held faces' size error (the first setup's outline tolerance) + the pocket's own
              tolerance (twice this machine's floor: draft.FLOOR_SHARE's rule), never under the
              0.001 in that lets a part go in (NILSSON): every part made to size goes in;
  locating  = the part is pushed against two walls before it is clamped (the fixed jaw and the
              pocket's left end; a plate's front and left walls), so a feature lands within the
              pocket's own tolerance + this machine's floor of its held faces, whatever the clearance.
When a feature's position tolerance is under the locating error, the fixture is refused and the
reason names the feature and by how much. A feature with no position_mm takes ISO 2768-1 class m
for the size of the faces it is held by (position_default).
"""
from __future__ import annotations

import copy
import json
import math

# ---------------------------------------------------------------- the numbers, with their sources
HAAS_05_0026 = ("Haas Tooling 05-0026, soft steel machinable vise jaws for a 6 in vise: 6.0 in (152.4 mm) wide, "
                "2.0 in (50.8 mm) tall, 1.5 in (38.1 mm) thick, screws 3.88 in (98.4 mm) apart, \"easily machined to "
                "the shape of your part\" (haastooling.com/p/05-0026)")
NILSSON = ("J. Nilsson, Machine Shop Tutorials, 'Making Soft Jaws': \"Proper depth - Usually 0.100-0.250\\\" grip\"; "
           "\"Add 0.001-0.002\\\" clearance (parts need to go in)\" "
           "(jonilsson.github.io/machine-shop-tutorials/shop_efficiency/making_soft_jaws). A shop tutorial, not a standard")
ISO_273 = "ISO 273 clearance holes for bolts, medium series: M3 3.4, M4 4.5, M5 5.5, M6 6.6, M8 9 mm"
ISO_261 = ("ISO 261 coarse pitch (M3 0.5, M4 0.7, M5 0.8, M6 1.0, M8 1.25 mm); tap drill = nominal less the pitch, "
           "the usual rule for about 75 % thread (as studioapi's reference part uses 4.2 mm for M5)")
ISO_4762 = "ISO 4762 socket head cap screw head diameter dk max: M3 5.5, M4 7, M5 8.5, M6 10, M8 13 mm"
NORDLOCK = ("Nord-Lock, 'Thread engagement in a tapped hole': the commonly cited minimum is about 1x the nominal "
            "diameter in steel and 2x in aluminium (nord-lock.com/insights/bolting-tips/2015/"
            "the-experts-thread-engagement-in-a-tapped-hole/)")
CARBIDE_TAPE = "Carbide 3D community: with tape and good coverage the part stays held (intent.stack CARBIDE_TAPE)"
HAAS_PARALLEL_SET = "Haas 09-0087 parallels, 1/8 in wide (intent.stack HAAS_PARALLEL_SET)"

HAAS_05_0029 = ("Haas Tooling 05-0029 (HMVJ-61.5A), aluminium machinable vise jaws for Haas 6 in vises: 6.0 in "
                "(152.4 mm) wide, 2.0 in (50.8 mm) tall, 1.5 in (38.1 mm) thick, screws 3.88 in (98.4 mm) apart, "
                "$42.97 (haastooling.com/p/05-0029, read 2026-12-22)")
AMES_2768 = ("ISO 2768-1:1989 Table 1, general tolerances for linear dimensions, class m (medium): 0.5 to 3 mm "
             "±0.1, over 3 to 6 ±0.1, over 6 to 30 ±0.2, over 30 to 120 ±0.3, over 120 to 400 ±0.5, over 400 to "
             "1000 ±0.8, over 1000 to 2000 ±1.2, over 2000 to 4000 ±2 (as reproduced at amesweb.info/fits-tolerances/"
             "iso-2768-linear-dimensions-tolerances.aspx)")
PITBULL = ("Mitee-Bite Pitbull clamp instructions (miteebite.com/wp-content/uploads/2026/04/PITBULL-INST-0426.pdf), "
           "metric 56060 tool steel blunt edge: A 7.62 (drill and tap from the workpiece edge), B 7.11, C 19.05 "
           "(width), D* 3.81 (minimum clamp height), E 14.48, F 19.05 mm, M6 cap screw, 22.5 N.m, 16000 N "
           "holding force, 0.610 mm total throw; \"Mill a slot for the Pitbull Clamp using B and C\"")

JAW_X_MM, JAW_Z_MM, JAW_T_MM = 152.4, 50.8, 38.1     # HAAS_05_0026 and HAAS_05_0029 (the same size)
# the jaw blanks a person can pick: aluminium by default (cheaper to cut and to buy), soft steel on request
JAWS = {"aluminium": {"material": "6061", "part": "Haas 05-0029", "label": "Aluminium jaws (Haas 05-0029)",
                      "source": f"{HAAS_05_0029}; the alloy is OtterCNC's reading (the page names none): 6061, "
                                "the library's aluminium"},
        "steel": {"material": "1018 steel", "part": "Haas 05-0026", "label": "Soft steel jaws (Haas 05-0026)",
                  "source": f"{HAAS_05_0026}; the grade is OtterCNC's reading of \"soft steel\": 1018, the "
                            "library's closest"}}
JAW_DEFAULT = "aluminium"
JAW_MATERIAL = JAWS[JAW_DEFAULT]["material"]
ISO_2768_M = ((3.0, 0.1), (6.0, 0.1), (30.0, 0.2), (120.0, 0.3), (400.0, 0.5), (1000.0, 0.8), (2000.0, 1.2),
              (4000.0, 2.0))    # (up to mm, ± mm): AMES_2768
# Pitbull 56060, metric (PITBULL): width C, length F, height E, tap distance A from the part's face,
# least clamp height D*, M6 cap screw
PB_C_MM, PB_F_MM, PB_E_MM, PB_A_MM, PB_DMIN_MM, PB_SCREW = 19.05, 19.05, 14.48, 7.62, 3.81, "M6"
PICKS = ("screws", "clamps", "tape")
GRIP_MIN_MM, GRIP_MAX_MM = 2.54, 6.35                # 0.100 to 0.250 in: NILSSON
CLEAR_MIN_MM = 0.0254                                # 0.001 in: NILSSON
LEDGE_MM = 3.175          # the ledge the part sits on: as wide as a 1/8 in parallel (HAAS_PARALLEL_SET), OtterCNC's choice
LEDGE_MIN_MM = 1.5875     # the narrowest ledge OtterCNC narrows to so a through-cut clears it: 1/16 in, half
                          # of LEDGE_MM. OtterCNC's choice, unverified
HAAS_05_0404 = ("Haas Tooling 05-0404, 6 in manual vise (Kurt DX6 pattern): [VO] Vise Opening 9.0 in (225.0 mm), "
                "[J1] Inner Jaw Range 0.0 to 9.08 in (0.0 to 230.6 mm), [JW] Jaw Width 6.0 in "
                "(haastooling.com/p/05-0404, read 2026-12-23)")
VISE_OPEN_MM = 225.0      # HAAS_05_0404 [VO]. The page gives it with the vise's own jaws and not their thickness,
                          # so the whole of each soft jaw is counted against it: OtterCNC's reading, errs toward refusing
RELIEF_R_MM = 2.0         # corner relief so a square corner of the part fits a pocket cut by a round tool:
                          # OtterCNC's choice, room for a 1/8 in end mill (r 1.59 mm) to clear the corner
WALL_MM = 3.175           # least jaw left at each end of the pocket: OtterCNC's choice, the ledge's width
BORDER_MM = 25.4          # plate beyond the pocket on every side, room to clamp the plate down: OtterCNC's choice
GRIP_SHARE = 0.5          # never more than half the part's height in the jaws or plate: OtterCNC's choice,
                          # so the features of the setup stand clear above them
FLOOR_SHARE = 2.0         # a pocket's tolerance: twice the machine floor (studioapi.draft.FLOOR_SHARE = 0.5)
ENGAGE_D = 2.0            # thread engagement in aluminium, diameters: NORDLOCK
SCREWS = {  # size: (clearance hole ISO_273, pitch ISO_261, head dk ISO_4762)
    "M3": (3.4, 0.5, 5.5), "M4": (4.5, 0.7, 7.0), "M5": (5.5, 0.8, 8.5), "M6": (6.6, 1.0, 10.0), "M8": (9.0, 1.25, 13.0)}
HOLE_MATCH_MM = 0.05      # a hole within this of a clearance size is that size's clearance hole

NUMBERS = {
    "jaw_blank_mm": {"value": [JAW_X_MM, JAW_T_MM, JAW_Z_MM], "source": HAAS_05_0026},
    "grip_mm": {"value": [GRIP_MIN_MM, GRIP_MAX_MM], "source": NILSSON},
    "clearance_min_mm": {"value": CLEAR_MIN_MM, "source": NILSSON},
    "ledge_mm": {"value": LEDGE_MM, "source": f"OtterCNC's choice: {HAAS_PARALLEL_SET}"},
    "ledge_min_mm": {"value": LEDGE_MIN_MM, "source": "OtterCNC's choice, unverified: half the 1/8 in ledge"},
    "vise_open_mm": {"value": VISE_OPEN_MM, "source": HAAS_05_0404},
    "relief_r_mm": {"value": RELIEF_R_MM, "source": "OtterCNC's choice: a 1/8 in end mill clears the corner"},
    "wall_mm": {"value": WALL_MM, "source": "OtterCNC's choice: the ledge's width"},
    "border_mm": {"value": BORDER_MM, "source": "OtterCNC's choice: room to clamp the plate"},
    "grip_share": {"value": GRIP_SHARE, "source": "OtterCNC's choice: the setup's features stand clear of the fixture"},
    "screws": {"value": SCREWS, "source": f"{ISO_273}; {ISO_261}; {ISO_4762}"},
    "engagement_d": {"value": ENGAGE_D, "source": NORDLOCK},
    "tape": {"value": None, "source": CARBIDE_TAPE},
    "jaws": {"value": {k: v["material"] for k, v in JAWS.items()}, "source": f"{HAAS_05_0029}; {HAAS_05_0026}"},
    "position_default": {"value": ISO_2768_M, "source": AMES_2768},
    "pitbull": {"value": {"C": PB_C_MM, "F": PB_F_MM, "E": PB_E_MM, "A": PB_A_MM, "D": PB_DMIN_MM}, "source": PITBULL},
}


class FixtureRefused(ValueError):
    pass


def _r(v: float, k: int = 4) -> float:
    return round(float(v), k)


def position_default(held_x: float, held_y: float) -> float:
    """A feature's position tolerance when none is given: ISO 2768-1 class m for the larger side of
    the faces the setup is held by (AMES_2768). OtterCNC's choice of which length to read the table
    at: a feature is located from those faces, at most that far from them."""
    n = max(float(held_x), float(held_y))
    for top, t in ISO_2768_M:
        if n <= top:
            return t
    return ISO_2768_M[-1][1]


def _positions(setup: dict) -> list[tuple[float, str, bool]]:
    """(± mm, feature name, given) for every feature of the setup, the default where none is given."""
    held = setup.get("held") or {}
    dflt = position_default(held.get("x") or 0, held.get("y") or 0)
    out = []
    for f in setup.get("features") or []:
        if f.get("suppressed"):
            continue
        v = (f.get("intent") or {}).get("position_mm")
        out.append((float(v) if v else dflt, f.get("name") or f.get("id"), bool(v)))
    return out


def _outline_tol(first: dict) -> float:
    for f in first.get("features") or []:
        if f.get("kind") == "profile" and (f.get("geometry") or {}).get("side", "outside") != "inside":
            return float((f.get("intent") or {}).get("tolerance_mm") or 0.0)
    return 0.0


def clearance(setup: dict, first: dict, floor_mm: float | None) -> dict:
    """The pocket clearance per side, how far a feature can land from its held faces, and the
    numbers they came from; raises FixtureRefused naming the feature whose position cannot be held."""
    fl = float(floor_mm or 0.0)
    part_err = _outline_tol(first)
    pocket_tol = max(FLOOR_SHARE * fl, CLEAR_MIN_MM)
    c = max(CLEAR_MIN_MM, part_err + pocket_tol)
    locate = pocket_tol + fl
    pos = _positions(setup)
    first_name = first.get("name") or "Setup 1"
    short = [(p, n, g) for p, n, g in pos if p < locate - 1e-9]
    if short:
        p, n, g = min(short)
        names = ", ".join(x[1] for x in sorted(short)[:3]) + (" and more" if len(short) > 3 else "")
        raise FixtureRefused(
            f"{setup.get('name')}: {n} must sit within ±{p:g} mm of the faces this setup is held by"
            f"{'' if g else ' (the ISO 2768-m default)'}. Pushed into the pocket's corner, a part lands within "
            f"±{pocket_tol:.3f} mm (the pocket) and the cut within ±{fl:.3f} mm (this machine): ±{locate:.3f} mm, "
            f"{locate - p:.3f} mm more than {n} allows. Loosen its position to ±{math.ceil(locate * 1000) / 1000:g} mm"
            + (f" (also {names})" if len(short) > 1 else "") + ", or hold this setup another way")
    tight = min(pos) if pos else (None, None, False)
    return {"clearance_mm": _r(c), "pocket_tol_mm": _r(pocket_tol), "part_err_mm": part_err, "floor_mm": _r(fl), "floor_known": floor_mm is not None,
            "locate_mm": _r(locate), "position_mm": tight[0], "position_feature": tight[1],
            "position_given": tight[2], "held_by": first_name}


def grip_for(z: float) -> float:
    g = min(GRIP_MAX_MM, GRIP_SHARE * z)
    if g < GRIP_MIN_MM - 1e-9:
        raise FixtureRefused(f"the part is {z:g} mm tall in this setup: half of it is under the {GRIP_MIN_MM:g} mm "
                             f"(0.100 in) least grip, too little to hold")
    return _r(g, 3)


def held_pieces(held: dict) -> list[list]:
    """Every piece of the held footprint (held.profiles when the part stands on more than one, else
    held.profile); [] when none is given (the pocket is then the held box)."""
    ps = held.get("profiles")
    if ps:
        return [p for p in ps if p and len(p) >= 3]
    p = held.get("profile")
    return [p] if p and len(p) >= 3 else []


def pockets(held: dict, x: float, y: float, c: float, dx: float, dy: float) -> list[list[list[float]]]:
    """One pocket polygon per piece of the held footprint (pieces whose pockets touch become one),
    largest first."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    pieces = held_pieces(held) or [None]
    u = unary_union([Polygon(pocket_polygon(p, x, y, c, dx, dy)) for p in pieces])
    polys = sorted(getattr(u, "geoms", [u]), key=lambda q: -q.area)
    return [[[_r(px), _r(py)] for px, py in list(q.exterior.coords)[:-1]] for q in polys]


def _face_mid(held: dict, L: float, W: float, tol: float = 0.01) -> tuple[float, float]:
    """(Y on the right face, X on the back face) where a clamp pushes: the middle of the largest piece
    of the footprint that reaches that face, the middle of the part when it stands on one."""
    from shapely.geometry import Polygon
    ps = [Polygon(p).bounds for p in held_pieces(held)]
    right = [b for b in ps if b[2] >= L - tol]
    back = [b for b in ps if b[3] >= W - tol]
    ry = (lambda b: (b[1] + b[3]) / 2)(max(right, key=lambda b: b[3] - b[1])) if len(ps) > 1 and right else W / 2
    bx = (lambda b: (b[0] + b[2]) / 2)(max(back, key=lambda b: b[2] - b[0])) if len(ps) > 1 and back else L / 2
    return _r(ry), _r(bx)


def _pocket_features(name: str, pks: list, grip: float, tol: float) -> list[dict]:
    if len(pks) == 1:
        return [_feature("pocket", name, {"polygon": pks[0]}, grip, tol)]
    return [_feature("pocket", f"{name} {i}", {"polygon": pk}, grip, tol) for i, pk in enumerate(pks, 1)]


def pocket_polygon(profile: list | None, x: float, y: float, c: float, dx: float, dy: float) -> list[list[float]]:
    """The held footprint moved by (dx, dy), grown by c, with a relief circle at each corner."""
    from shapely import affinity
    from shapely.geometry import Point, Polygon, box
    base = Polygon(profile) if profile and len(profile) >= 3 else box(0, 0, x, y)
    base = base if base.is_valid else base.buffer(0)
    g = affinity.translate(base, dx, dy).buffer(c, join_style="mitre")
    pts = list(affinity.translate(base, dx, dy).exterior.coords)[:-1]
    n = len(pts)
    for i, p in enumerate(pts):
        a, b = pts[i - 1], pts[(i + 1) % n]
        u = (a[0] - p[0], a[1] - p[1])
        v = (b[0] - p[0], b[1] - p[1])
        lu, lv = math.hypot(*u), math.hypot(*v)
        if lu < 1e-9 or lv < 1e-9:
            continue
        ang = math.degrees(math.acos(max(-1, min(1, (u[0] * v[0] + u[1] * v[1]) / (lu * lv)))))
        if ang < 150 and base.buffer(1e-6).contains(Point(p[0] - dx + (u[0] / lu + v[0] / lv) * 0.01,
                                                          p[1] - dy + (u[1] / lu + v[1] / lv) * 0.01)):
            g = g.union(Point(p).buffer(RELIEF_R_MM, 32))  # a convex corner: relieve it
    g = g.simplify(1e-4)
    return [[_r(px), _r(py)] for px, py in list(g.exterior.coords)[:-1]]


def _feature(kind: str, name: str, geometry: dict, depth: float, tol: float, matters: str = "tolerance") -> dict:
    from studioapi.draft import feature
    f = feature(kind, name, geometry, depth, matters, "fixture")
    f["intent"] = {**f["intent"], "tolerance_mm": _r(tol)}
    return f


def _screws(held: dict) -> tuple[str, list[dict]] | None:
    by: dict = {}
    for hole in held.get("holes") or []:
        for size, (clr, _p, _dk) in SCREWS.items():
            if abs(float(hole["dia"]) - clr) <= HOLE_MATCH_MM:
                by.setdefault(size, []).append(hole)
    ok = [(s, hs) for s, hs in by.items() if len(hs) >= 2]
    if not ok:
        return None
    return max(ok, key=lambda sh: (SCREWS[sh[0]][0], len(sh[1])))


def options(setup: dict, kind: str) -> list[dict]:
    """The ways this setup can be held, for the person to pick from (value, label, can)."""
    if kind == "mill":
        return [{"value": k, "label": v["label"], "can": True} for k, v in JAWS.items()]
    sc = _screws(setup.get("held") or {})
    return [{"value": "screws", "label": f"Screwed down through its own {sc[0]} holes" if sc else "Screwed down through its own holes",
             "can": bool(sc), "why": "" if sc else "no two clearance holes for a metric screw are cut before this setup"},
            {"value": "clamps", "label": "Two Pitbull clamps outside the part", "can": True},
            {"value": "tape", "label": "Taped into an MDF plate", "can": True}]


def _pick(setup: dict, kind: str) -> str:
    want = setup.get("fixture_pick")
    can = [o["value"] for o in options(setup, kind) if o["can"]]
    return want if want in can else can[0]


def _ledge(setup: dict, W: float, zp: float, c: float) -> float:
    """The ledge each jaw gives the part: LEDGE_MM (a quarter of the part at most), narrowed so every
    through-cut of the setup stays off it with the part lying c either way in the pocket, never under
    LEDGE_MIN_MM. Raises FixtureRefused naming the through-cut that leaves no ledge."""
    from studioapi.draft import bounds
    want = min(LEDGE_MM, W / 4)
    room, who = want, None
    for f in setup.get("features") or []:
        if f.get("suppressed") or f.get("kind") not in ("hole", "pocket", "slot", "profile") or float(f.get("depth") or 0) < zp - 1e-6:
            continue
        b = bounds(f)
        if b is None:
            continue
        near = min(b[1], W - b[3]) - c   # from the nearer face, less the clearance
        if near < room:
            room, who = near, f
    ledge = math.floor(room * 1000) / 1000
    if ledge >= want - 1e-9:
        return _r(want, 3)
    if ledge < min(LEDGE_MIN_MM, W / 4) - 1e-9:
        b = bounds(who)
        raise FixtureRefused(f"{setup.get('name')}: {who.get('name')} goes through the part {max(0.0, min(b[1], W - b[3])):g} mm "
                             f"from its {'front' if b[1] <= W - b[3] else 'back'} face. In soft jaws the part sits on a ledge of each "
                             f"jaw and can lie {c:g} mm either way in the pocket, so the cut would go into the jaw: hold this "
                             "setup another way, or move the feature in from the face")
    return _r(ledge, 3)


def design_one(setup: dict, first: dict, kind: str, floor_mm: float | None) -> tuple[dict, dict, dict]:
    """(fixture setup, the served setup's stack, the served setup's fixture record). Raises FixtureRefused."""
    held = setup["held"]
    L, W, zp = float(held["x"]), float(held["y"]), float(held["z"])
    grip = grip_for(zp)
    cl = clearance(setup, first, floor_mm)
    c = cl["clearance_mm"]
    pick = _pick(setup, kind)
    where = "the fixed jaw and the left end of the pocket" if kind == "mill" else "the front and left walls of the pocket"
    pos_src = "the feature's own position tolerance" if cl["position_given"] else f"no position given: {AMES_2768}"
    lines = [{"text": f"the part sits {grip:g} mm deep in the pocket and stands {zp - grip:g} mm above it",
              "source": f"{NILSSON}; at most {GRIP_SHARE:.0%} of its height: OtterCNC's choice"},
             {"text": f"{c:g} mm clearance on each side, so a part cut to size goes in: its held faces ±{cl['part_err_mm']:g} mm "
                      f"({cl['held_by']}'s outline) plus the pocket's ±{cl['pocket_tol_mm']:g} mm",
              "source": f"the setup's own tolerances and this machine's floor; least 0.001 in: {NILSSON}"},
             {"text": f"push the part against {where} before it is clamped: every feature then lands within "
                      f"±{cl['locate_mm']:g} mm of its held faces (the pocket ±{cl['pocket_tol_mm']:g}, "
                      f"{'this machine ±' + format(cl['floor_mm'], 'g') if cl.get('floor_known', True) else 'no machine picked yet, so not its error'}); the tightest, {cl['position_feature']}, allows ±{cl['position_mm']:g} mm",
              "source": f"OtterCNC's choice: locating on two walls takes the clearance out of the position; {pos_src}"}]
    base = {k: copy.deepcopy(v) for k, v in setup.items()
            if k not in ("features", "stack", "fixture", "held", "frame", "up", "fixture_pick", "faceoff")}
    fid = f"fx{setup['id']}"
    opts = options(setup, kind)
    if kind == "mill":
        jaw = JAWS[pick]
        ledge = _ledge(setup, W, zp, c)
        if L + 2 * (c + RELIEF_R_MM + WALL_MM) > JAW_X_MM:
            raise FixtureRefused(f"{setup.get('name')}: the part is {L:g} mm long here and the soft jaws are "
                                 f"{JAW_X_MM:g} mm: it does not fit them. Turn it in the vise or hold it another way")
        need = W - 2 * ledge + 2 * JAW_T_MM
        if need > VISE_OPEN_MM + 1e-9:
            raise FixtureRefused(f"{setup.get('name')}: the part is {W:g} mm across the vise here: a {W - 2 * ledge:g} mm "
                                 f"spacer and two {JAW_T_MM:g} mm soft jaws need {need:g} mm and the Haas 6 in vise opens "
                                 f"{VISE_OPEN_MM:g} mm ({HAAS_05_0404}). Turn the part in the vise, or hold it another way")
        sx, sy = JAW_X_MM, 2 * JAW_T_MM + W - 2 * ledge
        ox, oy = (JAW_X_MM - L) / 2, JAW_T_MM - ledge
        pks = pockets(held, L, W, c, ox, oy)
        feats = _pocket_features("Jaw pocket", pks, grip, cl["pocket_tol_mm"])
        fx = {**base, "id": fid, "role": "fixture", "serves": setup["id"], "name": f"Soft jaws for {setup.get('name')}",
              "stock": {"mode": "fixed", "x": _r(sx), "y": _r(sy), "z": JAW_Z_MM, "material": jaw["material"],
                        "sides": 0, "top": 0, "bottom": 0},
              "features": feats, "stack": {"version": 1, "under": "auto"},
              "post": {**(setup.get("post") or {}), "program": f"{(setup.get('post') or {}).get('program', '1001')}-jaws",
                       "comment": f"soft jaws for {setup.get('name')}"}}
        top = _r(zp - grip, 3)
        here = [[[_r(x - ox), _r(y - oy)] for x, y in pk] for pk in pks]
        pocket_here = here[0] if len(here) == 1 else here   # one polygon, or one per piece
        stack = {"version": 1, "under": "parallels", "hold": "vise", "through": "skin", "above_jaws_mm": top,
                 # the ledges as the part can lie on them: c either way in the pocket (pushed to the fixed jaw)
                 "parallels": [{"y0": 0.0, "y1": _r(min(W / 2, ledge + c)), "height_mm": _r(JAW_Z_MM - grip, 3)},
                               {"y0": _r(max(W / 2, W - ledge - c)), "y1": _r(W), "height_mm": _r(JAW_Z_MM - grip, 3)}],
                 "around": [], "fixture": {"kind": "softjaws", "top_mm": top, "outer": [_r(-ox), _r(-oy), _r(sx - ox), _r(sy - oy)],
                                           "pocket": pocket_here}}
        lines += [{"text": f"two {'aluminium' if pick == 'aluminium' else 'soft steel'} jaw blanks ({jaw['part']}) "
                           f"{JAW_X_MM:g} x {JAW_T_MM:g} x {JAW_Z_MM:g} mm, clamped on a {W - 2 * ledge:g} mm "
                           f"spacer so their faces stand that far apart; the pocket is cut across both", "source": jaw["source"]},
                  {"text": f"the part sits on a {ledge:g} mm ledge of each jaw and can lie {c:g} mm either way in the pocket: "
                           f"through-cuts stay more than {_r(ledge + c, 3):g} mm from its front and back faces",
                   "source": NUMBERS["ledge_mm"]["source"] + ("" if ledge >= min(LEDGE_MM, W / 4) - 1e-9 else
                             f"; narrowed from {min(LEDGE_MM, W / 4):g} mm so a through-cut clears it, at least "
                             f"{LEDGE_MIN_MM:g} mm ({NUMBERS['ledge_min_mm']['source']})")},
                  {"text": f"the spacer and both jaws take {_r(need, 3):g} mm of the vise's {VISE_OPEN_MM:g} mm opening",
                   "source": HAAS_05_0404},
                  {"text": f"a {RELIEF_R_MM:g} mm relief in each corner of the pocket so a square corner fits",
                   "source": NUMBERS["relief_r_mm"]["source"]}]
        boxes = _jaw_boxes(L, W, zp, grip, ox, oy, sx, sy, c, ledge)
        rec = {"kind": "softjaws", "setup": fid, "grip_mm": grip, "clearance": cl, "material": jaw["material"],
               "pick": pick, "options": opts, "blank_mm": [_r(sx), _r(sy), JAW_Z_MM], "spacer_mm": _r(W - 2 * ledge),
               "ledge_mm": ledge, "jaw_offset": [_r(ox), _r(oy)], "lines": lines, "boxes": boxes,
               "holding": f"held in {'aluminium' if pick == 'aluminium' else 'soft steel'} soft jaws OtterCNC designed, "
                          f"{grip:g} mm deep in a pocket of its shape, pushed against the fixed jaw and the pocket's left end"}
        return fx, stack, rec
    # a router: a fixture plate
    B = BORDER_MM
    sx, sy = L + 2 * B, W + 2 * B
    pks = pockets(held, L, W, c, B, B)
    feats = _pocket_features("Plate pocket", pks, grip, cl["pocket_tol_mm"])
    around, clamps = [], []
    if pick == "screws":
        size, holes = _screws(held)
        clr, pitch, dk = SCREWS[size]
        d = float(size[1:])
        tap = _r(d - pitch, 3)
        engage = ENGAGE_D * d
        th = math.ceil(grip + engage + grip)
        mat, hold = "6061", "screws"
        for i, hole in enumerate(holes, 1):
            feats.append(_feature("hole", f"Tap drill {size} {i}", {"cx": _r(hole["x"] + B), "cy": _r(hole["y"] + B), "dia": tap},
                                  grip + engage, max(cl["pocket_tol_mm"], 0.05)))
            around.append({"kind": "screw", "rect": [_r(hole["x"] - dk / 2), _r(hole["y"] - dk / 2),
                                                     _r(hole["x"] + dk / 2), _r(hole["y"] + dk / 2)]})
        lines += [{"text": f"an aluminium plate {sx:g} x {sy:g} x {th} mm; the part is screwed down through its own "
                           f"{len(holes)} {size} clearance holes (from Setup {holes[0]['setup']}) into {size} x {pitch:g} "
                           f"threads tapped {engage:g} mm deep ({tap:g} mm tap drill)",
                   "source": f"{ISO_273}; {ISO_261}; {NORDLOCK}"},
                  {"text": f"the screw heads ({dk:g} mm across) stand on the part: no cut goes over them", "source": ISO_4762},
                  {"text": f"the plate floor under the threads is as thick as the pocket is deep ({grip:g} mm)",
                   "source": "OtterCNC's choice: the plate stays stiff under the pocket"}]
        holding = f"screwed down through its own {size} holes into an aluminium plate OtterCNC designed, {grip:g} mm deep in a pocket of its shape"
    elif pick == "clamps":
        if grip < PB_DMIN_MM - 1e-9:
            raise FixtureRefused(f"{setup.get('name')}: the part stands {grip:g} mm in the pocket and a Pitbull clamp needs "
                                 f"at least {PB_DMIN_MM:g} mm of it to grip: pick tape, or hold it another way")
        d = 6.0
        clr, pitch, dk = SCREWS[PB_SCREW]
        tap = _r(d - pitch, 3)
        engage = ENGAGE_D * d
        th = math.ceil(grip + engage + grip)
        mat, hold = "6061", "clamps"
        # one clamp at the part's right face (pushes it left), one at its back face (pushes it to the front)
        # each against a piece the part stands on that reaches that face (a part on two legs: on a leg)
        ry, bx = _face_mid(held, L, W)
        spots = [("right", (L, ry - PB_C_MM / 2, L + PB_F_MM, ry + PB_C_MM / 2), (L + PB_A_MM, ry)),
                 ("back", (bx - PB_C_MM / 2, W, bx + PB_C_MM / 2, W + PB_F_MM), (bx, W + PB_A_MM))]
        for i, (face, (x0, y0, x1, y1), (hx, hy)) in enumerate(spots, 1):
            feats.append(_feature("pocket", f"Clamp slot {i}", {"rect": [_r(x0 + B), _r(y0 + B), _r(x1 + B), _r(y1 + B)]},
                                  grip, 0.2, "cosmetic"))
            feats.append(_feature("hole", f"Tap drill M6 {i}", {"cx": _r(hx + B), "cy": _r(hy + B), "dia": tap},
                                  grip + engage, 0.05))
            around.append({"kind": "clamp", "rect": [_r(x0), _r(y0), _r(x1), _r(y1)]})
            clamps.append({"face": face, "rect": [_r(x0), _r(y0), _r(x1), _r(y1)]})
        lines += [{"text": f"an aluminium plate {sx:g} x {sy:g} x {th} mm; two Mitee-Bite Pitbull 56060 clamps "
                           f"({PB_C_MM:g} mm wide, {PB_E_MM:g} mm tall, M6, 16000 N each) stand in slots at the part's "
                           "right and back faces and push it into the pocket's front-left corner", "source": PITBULL},
                  {"text": f"each clamp's M6 hole is tapped {PB_A_MM:g} mm from the part's face, {engage:g} mm deep "
                           f"({tap:g} mm tap drill)", "source": f"{PITBULL}; {ISO_261}; {NORDLOCK}"},
                  {"text": "the clamps stay outside the part: no cut goes over them", "source": "intent.stack around (clamp)"},
                  {"text": f"the plate floor under the threads is as thick as the pocket is deep ({grip:g} mm)",
                   "source": "OtterCNC's choice: the plate stays stiff under the pocket"}]
        holding = f"held by two Pitbull clamps outside the part in an aluminium plate OtterCNC designed, {grip:g} mm deep in a pocket of its shape"
    else:
        th = math.ceil(2 * grip)
        mat, hold = "mdf", "tape"
        lines += [{"text": f"an MDF plate {sx:g} x {sy:g} x {th} mm; the part is taped into the pocket", "source": CARBIDE_TAPE},
                  {"text": f"the plate floor is as thick as the pocket is deep ({grip:g} mm)",
                   "source": "OtterCNC's choice: the plate stays stiff under the pocket"}]
        holding = f"taped into an MDF plate OtterCNC designed, {grip:g} mm deep in a pocket of its shape"
    lines.append({"text": f"the plate reaches {B:g} mm past the pocket on every side", "source": NUMBERS["border_mm"]["source"]})
    fx = {**base, "id": fid, "role": "fixture", "serves": setup["id"], "name": f"Fixture plate for {setup.get('name')}",
          "stock": {"mode": "fixed", "x": _r(sx), "y": _r(sy), "z": float(th), "material": mat, "sides": 0, "top": 0, "bottom": 0},
          "features": feats, "stack": {"version": 1, "under": "auto"},
          "post": {**(setup.get("post") or {}), "program": f"{(setup.get('post') or {}).get('program', '1001')}-plate",
                   "comment": f"fixture plate for {setup.get('name')}"}}
    top = _r(zp - grip, 3)
    stack = {"version": 1, "under": "plate", "layer": {"material": mat, "thickness_mm": float(th)}, "hold": hold,
             "through": "skin", "around": around,
             "fixture": {"kind": "plate", "top_mm": top, "outer": [-B, -B, _r(L + B), _r(W + B)],
                         "pocket": (lambda h: h[0] if len(h) == 1 else h)([[[_r(x - B), _r(y - B)] for x, y in pk] for pk in pks])}}
    boxes = _plate_boxes(L, W, zp, grip, B, th, c, [a for a in around if a["kind"] == "screw"], mat)
    for cp in clamps:
        x0, y0, x1, y1 = cp["rect"]
        boxes.append(_box("Pitbull clamp", x0, y0, x1, y1, -zp, -zp + PB_E_MM, "#3c8f5a"))
    rec = {"kind": "plate", "setup": fid, "grip_mm": grip, "clearance": cl, "material": mat, "hold": hold,
           "pick": pick, "options": opts, "blank_mm": [_r(sx), _r(sy), float(th)], "lines": lines, "boxes": boxes,
           "holding": holding,
           **({"screws": {"size": _screws(held)[0], "count": len(_screws(held)[1])}} if pick == "screws" else {}),
           **({"clamps": clamps} if clamps else {})}
    return fx, stack, rec


def _box(name, x0, y0, x1, y1, z0, z1, color):
    return {"name": name, "x0": _r(x0, 3), "y0": _r(y0, 3), "x1": _r(x1, 3), "y1": _r(y1, 3), "z0": _r(z0, 3), "z1": _r(z1, 3), "color": color}


def _jaw_boxes(L, W, zp, grip, ox, oy, sx, sy, c, ledge) -> list[dict]:
    """The jaws in the served setup's stock mm (top face Z 0), drawn as boxes around the pocket."""
    col, top, floor, bot = "#5b6577", -(zp - grip), -zp, -zp - (JAW_Z_MM - grip)
    x0, x1 = -ox, sx - ox
    out = []
    for name, ya, yb in (("soft jaw", -oy, ledge), ("soft jaw", W - ledge, sy - oy)):
        out.append(_box(name, x0, ya, x1, yb, bot, floor, col))  # under the pocket floor
    out += [_box("soft jaw", x0, -oy, x1, -c, floor, top, col), _box("soft jaw", x0, W + c, x1, sy - oy, floor, top, col),
            _box("soft jaw", x0, -c, -c, W + c, floor, top, col), _box("soft jaw", L + c, -c, x1, W + c, floor, top, col)]
    return out


def _plate_boxes(L, W, zp, grip, B, th, c, around, mat="6061") -> list[dict]:
    # the colours Studio draws an aluminium plate and an MDF sheet with (studio/js/ws/stack.js stackBoxes)
    col = "#d9b98c" if mat == "mdf" else "#8d96a6"
    top, floor, bot = -(zp - grip), -zp, -zp - (th - grip)
    out = [_box("fixture plate", -B, -B, L + B, W + B, bot, floor, col),
           _box("fixture plate", -B, -B, L + B, -c, floor, top, col), _box("fixture plate", -B, W + c, L + B, W + B, floor, top, col),
           _box("fixture plate", -B, -c, -c, W + c, floor, top, col), _box("fixture plate", L + c, -c, L + B, W + c, floor, top, col)]
    for a in around:
        x0, y0, x1, y1 = a["rect"]
        out.append(_box("screw head", x0, y0, x1, y1, 0, 5, "#c7a23a"))
    return out


# ---------------------------------------------------------------- a mill: the part cut free in a vise
# A vise holds the blank by its sides, so a cut-out (an outside profile through the whole part) cannot
# go through the blank the vise holds: the tool would go into the parallels and the jaws. A machinist
# leaves stock under the part for the vise and faces it off in a second operation, the part flipped
# into soft jaws. On a mill OtterCNC does the same (Haas walk, 2026-12-23):
FACEOFF_MM = 6.35         # 0.250 in left under the part: the blank is the part plus this. OtterCNC's choice,
                          # the top of NILSSON's grip range, so the vise grips it with room to spare
VISE_GRIP_MM = 3.175      # how much of it the vise jaws grip: 0.125 in, inside NILSSON's 0.100 to 0.250 in;
                          # the deepest cut of the part then stays FACEOFF_MM - VISE_GRIP_MM above the jaws
FLIP = {"+Z": "-Z", "-Z": "+Z", "+X": "-X", "-X": "+X", "+Y": "-Y", "-Y": "+Y"}
NUMBERS["faceoff_mm"] = {"value": FACEOFF_MM, "source": f"OtterCNC's choice: the top of the grip range ({NILSSON})"}
NUMBERS["vise_grip_mm"] = {"value": VISE_GRIP_MM, "source": NILSSON}


def _outline_feature(setup: dict) -> dict | None:
    """The setup's outside profile (the part's cut-out), when it has one."""
    for f in setup.get("features") or []:
        if f.get("kind") == "profile" and not f.get("suppressed") and (f.get("geometry") or {}).get("side", "outside") != "inside":
            return f
    return None


def _outline_ring(f: dict) -> list[list[float]]:
    g = f.get("geometry") or {}
    if g.get("polygon"):
        return [[float(x), float(y)] for x, y in g["polygon"]]
    x0, y0, x1, y1 = (float(v) for v in g["rect"])
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


# How a part whose outline goes through it is held: the person's answer (intent/fixture.hold_question,
# asked on the Plan step; the plan waits for it). Kept on the first setup as "outline_hold".
#   softjaws  FACEOFF_MM under it; Setup 2 flips it into soft jaws OtterCNC designs, and faces it off
#   vise      FACEOFF_MM under it; Setup 2 flips it onto parallels in the vise (a part with square sides)
#   mine      FACEOFF_MM under it, one setup: the outline stops at the part's bottom, the person takes the
#             rest off their own way
#   blank     no stock added: the outline cuts through the blank on whatever Setup says is under it
OUTLINE_HOLD = ("softjaws", "vise", "mine", "blank")


def hold_words(option: str, part_mm: float) -> str:
    """What an answer does, for an assistant to tell the person (the page's own words: HOLD_WORDS in
    studio/js/views/flow_logic.js). An assistant given only the keys guessed two of them wrong."""
    t = f"{FACEOFF_MM:g} mm"
    return {"softjaws": f"Leave {t} of extra stock under the part. Setup 2 flips it into soft jaws OtterCNC designs and faces the {t} off.",
            "vise": f"Leave {t} of extra stock under the part. Setup 2 flips it onto parallels in the vise, held by its square sides, and faces the {t} off.",
            "mine": f"Leave {t} of extra stock under the part. One setup: the outline stops at the part's bottom ({part_mm:g} mm) and the person removes the {t} themselves.",
            "blank": "No extra stock under the part. The outline is still cut, through the blank's full depth, and the person holds it their own way "
                     "(they say on Setup what is under and around it)."}[option]


def _case(doc: dict, kind: str) -> dict | None:
    """The first setup when it is the face-off case (a mill, one part setup, an outside profile through
    the part, held in a vise or not said yet), else None."""
    if kind != "mill":
        return None
    setups = doc.get("setups") or []
    parts = [s for s in setups if s.get("role") != "fixture"]
    mine = [s for s in parts if s.get("faceoff")]
    if not parts or len(parts) - len(mine) != 1 or len(mine) > 1:
        return None
    s0 = parts[0]
    st0 = s0.get("stack") or {}
    if (st0 and st0.get("under") != "auto" and st0.get("hold") != "vise") or st0.get("fixture"):
        return None
    ol = _outline_feature(s0)
    stock = s0.get("stock") or {}
    part_z = float(stock.get("z") or 0) + float(stock.get("top") or 0)
    if ol is None or part_z <= 0 or float(ol.get("depth") or 0) < part_z - 1e-6:
        return None
    choice = s0.get("outline_hold")
    if choice not in OUTLINE_HOLD:
        choice = "blank" if s0.get("faceoff") is False else None
    return {"s0": s0, "st0": st0, "ol": ol, "part_z": part_z, "bottom": float(stock.get("bottom") or 0),
            "mine": mine, "choice": choice}


def _rect(ring: list) -> bool:
    """An outline with square sides a vise can hold flipped (an axis-aligned rectangle)."""
    pts = [tuple(p) for p in ring]
    if len(pts) != 4:
        return False
    xs, ys = sorted({round(p[0], 4) for p in pts}), sorted({round(p[1], 4) for p in pts})
    return len(xs) == 2 and len(ys) == 2


def hold_question(doc: dict, kind: str) -> dict | None:
    """The question the Plan step asks before a mill plans a part whose outline goes through it:
    how it is held (OUTLINE_HOLD), with the options this part allows and the answer so far (None:
    not answered, the plan waits). None when there is nothing to ask (a router, a part not cut out,
    a blank the person set the bottom of themselves)."""
    c = _case(doc, kind)
    if c is None:
        return None
    if c["choice"] is None and c["bottom"] and c["bottom"] != FACEOFF_MM and not c["mine"]:
        return None
    opts = [o for o in OUTLINE_HOLD if o != "vise" or _rect(_outline_ring(c["ol"]))]
    return {"key": "outline_hold", "setup": c["s0"].get("id"), "answer": c["choice"], "options": opts,
            "meaning": {o: hold_words(o, c["part_z"]) for o in opts},
            "faceoff_mm": FACEOFF_MM, "part_mm": c["part_z"], "outline": c["ol"].get("name") or c["ol"].get("id")}


def faceoff(doc: dict, kind: str) -> dict:
    """On a mill, a one-setup part cut out of a blank held in a vise is held the way the person
    answered (outline_hold, hold_question): FACEOFF_MM of stock under it (the vise grips VISE_GRIP_MM
    of that) and a second setup, flipped, that faces that stock off to the part's thickness, held in
    the soft jaws design() then makes for it or in the vise; or the stock left and no second setup;
    or nothing added. Not answered: nothing is added (the plan waits for the answer). The stack the
    first setup is planned with is set to match when the person has not set one. Anything else
    comes back unchanged: a router, a part already in several setups, a setup held another way."""
    c = _case(doc, kind)
    if c is None:
        if kind != "mill":
            return _off_the_mill(doc)
        parts = [s for s in (doc.get("setups") or []) if s.get("role") != "fixture"]
        return _drop_faceoff(doc) if any(s.get("faceoff") for s in parts) else doc
    s0, st0, ol, part_z, mine, choice = c["s0"], c["st0"], c["ol"], c["part_z"], c["mine"], c["choice"]
    bottom = c["bottom"]
    if choice is None and bottom and bottom != FACEOFF_MM and not mine:
        return doc   # a bottom the person set: their blank, their plan
    if choice in (None, "blank"):
        return _drop_faceoff(doc) if mine or bottom == FACEOFF_MM else doc
    stock = s0.get("stock") or {}
    out = copy.deepcopy(doc)
    s0 = next(s for s in out["setups"] if s.get("id") == s0["id"])
    s0["stock"] = {**s0["stock"], "bottom": FACEOFF_MM}
    fr = stock_frame(s0)
    if not st0 or st0.get("under") == "auto":
        w = min(3.175, fr["y"] / 4)   # intent.stack.PARALLEL_W_MM
        s0["stack"] = {"version": 1, "under": "parallels", "hold": "vise", "through": "skin",
                       "above_jaws_mm": _r(fr["z"] - VISE_GRIP_MM, 3),
                       "parallels": [{"y0": 0.0, "y1": _r(w, 3), "height_mm": 12.7},
                                     {"y0": _r(fr["y"] - w, 3), "y1": _r(fr["y"], 3), "height_mm": 12.7}],
                       "around": []}
    if choice == "mine":   # one setup: the stock under the part stays for the person to take off
        gone = {s["id"] for s in mine}
        out["setups"] = [s for s in out["setups"] if s["id"] not in gone and s.get("serves") not in gone]
        return out
    ring = _outline_ring(ol)
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    L, W = max(xs) - min(xs), max(ys) - min(ys)
    # turned over about X: the part's front stays at the front, its bottom comes up
    prof = [[_r(x - min(xs)), _r(max(ys) - y)] for x, y in reversed(ring)]
    zt = part_z + FACEOFF_MM
    m = blank_margins(stock, L, W) if stock.get("mode") == "model" else (max(0.0, (fr["x"] - L) / 2),) * 4
    from studioapi.draft import feature
    face = feature("face", "Face to thickness", {"rect": [_r(-m[0]), _r(-m[3]), _r(L + m[2]), _r(W + m[1])]}, FACEOFF_MM,
                   "tolerance", "fixture")
    face["intent"] = {**face["intent"], "position_mm": position_default(L, W)}
    old = mine[0] if mine else None
    if old is not None:
        face["id"] = ((old.get("features") or [{}])[0]).get("id", face["id"])
    sid = old["id"] if old else f"{s0['id']}-faceoff"
    up = FLIP.get(s0.get("up") or "+Z", "-Z")
    words = {"+Z": "top", "-Z": "bottom", "+X": "right", "-X": "left", "+Y": "back", "-Y": "front"}
    new = {**copy.deepcopy({k: v for k, v in s0.items()
                            if k not in ("features", "stack", "fixture", "faceoff", "frame", "outline_hold")}),
           "id": sid, "name": f"Setup 2 ({words[up]} face up)", "role": "part", "faceoff": True, "up": up,
           "stock": {**s0["stock"], "mode": "fixed", "x": _r(L), "y": _r(W), "z": _r(zt), "sides": 0, "top": 0, "bottom": 0},
           "features": [face],
           "post": {**(s0.get("post") or {}), "program": f"{(s0.get('post') or {}).get('program', '1001')}-op2",
                    "comment": f"{words[up]} face up: face to thickness"}}
    if choice == "softjaws":
        new["held"] = {"x": _r(L), "y": _r(W), "z": _r(zt), "band_mm": min(6.35, zt), "profile": prof, "holes": []}
        new["stack"] = (old or {}).get("stack") if old is not None and old.get("held") else {"version": 1, "under": "auto"}
    else:  # flipped onto two parallels in the vise, gripped by its machined sides below the face-off
        grip = max(GRIP_MIN_MM, min(zt - FACEOFF_MM - 1.0, 0.5 * zt))
        w = min(3.175, W / 4)
        keep = (old or {}).get("stack") if old is not None and not old.get("held") else None
        new["stack"] = keep or {"version": 1, "under": "parallels", "hold": "vise", "through": "skin",
                                "above_jaws_mm": _r(zt - grip, 3),
                                "parallels": [{"y0": 0.0, "y1": _r(w, 3), "height_mm": 12.7},
                                              {"y0": _r(W - w, 3), "y1": _r(W, 3), "height_mm": 12.7}],
                                "around": []}
    if old is not None:   # in its place, so design() finds the jaws it made before and keeps their plan
        out["setups"] = [new if s.get("faceoff") and s.get("role") != "fixture" else s for s in out["setups"]]
        if choice == "vise":   # no jaws for a setup held in the vise
            out["setups"] = [s for s in out["setups"] if s.get("serves") != sid]
    else:
        out["setups"].append(new)
    return out


def _off_the_mill(doc: dict) -> dict:
    """A job answered on a mill and moved to a router: the vise, its parallels, the stock under the part and
    the flip go; a router holds the part on its bed with tabs. Any other job comes back unchanged."""
    if not any(s.get("outline_hold") or s.get("faceoff") for s in doc.get("setups") or []):
        return doc
    out = _drop_faceoff(doc)
    for s in out["setups"]:
        s.pop("outline_hold", None)
        if (s.get("stack") or {}).get("hold") == "vise":
            s["stack"] = {"version": 1, "under": "auto"}
    return out


def _drop_faceoff(doc: dict) -> dict:
    out = copy.deepcopy(doc)
    gone = {s["id"] for s in out["setups"] if s.get("faceoff")}
    out["setups"] = [s for s in out["setups"] if s["id"] not in gone and s.get("serves") not in gone]
    for s in out["setups"]:
        if s.get("role") != "fixture" and not s.get("faceoff") and float((s.get("stock") or {}).get("bottom") or 0) == FACEOFF_MM:
            s["stock"] = {**s["stock"], "bottom": 0}
    return out


def design(doc: dict, kind: str, floor_mm: float | None) -> tuple[dict, list[str]]:
    """A new document: a fixture setup before every part setup that has "held", and that setup's
    stack set from it; refusals on the setup as fixture.refused. Old one-setup jobs come back
    unchanged, except on a mill, where a part cut out of a vise-held blank gets its face-off setup
    first (faceoff). A fixture whose features did not change keeps its plan; one that did is stale."""
    doc = faceoff(doc, kind)
    setups = doc.get("setups") or []
    if not any(s.get("held") for s in setups):
        return doc, []
    out = copy.deepcopy(doc)
    parts = [s for s in out["setups"] if s.get("role") != "fixture"]
    old = {s.get("serves"): s for s in out["setups"] if s.get("role") == "fixture"}
    job = out.setdefault("job", {})
    per = job.setdefault("per_setup", {})
    notes, new = [], []
    for k, s in enumerate(parts):
        if k == 0 or not s.get("held"):
            new.append(s)
            continue
        try:
            try:
                from studioapi.draft import DraftError, held_of
                held_of(s["held"], f"{s.get('name')}: held")
            except DraftError as exc:   # a document saved before held was checked, or written by hand
                raise FixtureRefused(f"{exc}. Bring the part in again to read how this setup is held") from None
            fx, stack, rec = design_one(s, parts[0], kind, floor_mm)
        except FixtureRefused as exc:
            s["fixture"] = {"refused": str(exc)}
            s["stack"] = {"version": 1, "under": "auto"}
            notes.append(str(exc))
            new.append(s)
            continue
        prev = old.get(s["id"])
        same = prev is not None and _shape(prev) == _shape(fx)
        if not same:
            for sid in (fx["id"], s["id"]):
                st = per.get(sid)
                if st:
                    per[sid] = {**st, "stale": sorted(set((st.get("stale") or []) + ["plan", "setup", "cut", "check"]))}
            if prev is not None:  # the same feature keeps its id, so its pins and history follow it
                ids = {p.get("name"): p.get("id") for p in prev.get("features") or []}
                fx["features"] = [{**f, "id": ids.get(f["name"], f["id"])} for f in fx["features"]]
        else:
            fx = {**fx, "features": prev["features"]}
        per.setdefault(fx["id"], {})["material"] = fx["stock"]["material"]
        s["stack"], s["fixture"] = stack, rec
        new += [fx, s]
    out["setups"] = new
    return out, notes


def _shape(fx: dict) -> str:
    """What a fixture's plan rests on: its blank and its features. Keys Studio adds when it loads a
    document (normalizeDoc: stock sides/top/bottom, key order) do not count as a change."""
    st = fx.get("stock") or {}
    return json.dumps([[st.get(k) for k in ("x", "y", "z", "material")],
                       [(f["name"], f["kind"], f["geometry"], f["depth"], (f.get("intent") or {}).get("tolerance_mm"))
                        for f in fx["features"]]], sort_keys=True)


# ---------------------------------------------------------------- a setup as the planner's job spec
# The same conversion as tools/studio/js/ws/doc.js toJobSpec (the Studio plans in the browser), for
# the kinds a STEP import and a fixture make: hole (bore), pocket, profile. Tested against it in
# studio/test/fixture.test.mjs.
_FINISH = {"any": "rough", "machined": "standard", "smooth": {"ra_um": 1.6}, "fine": {"ra_um": 0.8}}
_PRI = {"fastest": "time", "balanced": "balanced", "accurate": "accuracy"}
_SOLVER = {"hole": "bore", "pocket": "pocket", "profile": "profile", "slot": "slot", "face": "face", "engrave": "engrave",
           "vcarve": "vcarve", "chamfer": "chamfer"}


def _shift(g: dict, dx: float, dy: float) -> dict:
    o = dict(g)
    if "rect" in g:
        o["rect"] = [g["rect"][0] + dx, g["rect"][1] + dy, g["rect"][2] + dx, g["rect"][3] + dy]
    if "polygon" in g:
        o["polygon"] = [[p[0] + dx, p[1] + dy] for p in g["polygon"]]
    if "islands" in g:
        o["islands"] = [[r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy] if len(r) == 4 and isinstance(r[0], (int, float))
                        else [[p[0] + dx, p[1] + dy] for p in r] for r in g["islands"]]
    if "paths" in g:
        o["paths"] = [[[p[0] + dx, p[1] + dy] for p in q] for q in g["paths"]]
    if "text" in g:
        o["x"], o["y"] = g.get("x", 0.0) + dx, g.get("y", 0.0) + dy
    if "cx" in g:
        o["cx"], o["cy"] = g["cx"] + dx, g["cy"] + dy
    if "a" in g:
        o["a"], o["b"] = [g["a"][0] + dx, g["a"][1] + dy], [g["b"][0] + dx, g["b"][1] + dy]
    return o


def blank_margins(st: dict, w: float, d: float) -> tuple[float, float, float, float]:
    """Spare stock past the part: left, front, right, back (mm). studio/js/ws/doc.js blankMargins is the same rule."""
    k = st.get("blank") or {}
    if not (float(k.get("x") or 0) > 0 and float(k.get("y") or 0) > 0):
        s = float(st.get("sides") or 0)
        return s, s, s, s
    from studioapi.draft import OUTLINE_SIDES_MM
    sx, sy = max(0.0, float(k["x"]) - w), max(0.0, float(k["y"]) - d)
    corner = k.get("at") == "corner"
    left, front = (min(OUTLINE_SIDES_MM, sx / 2), min(OUTLINE_SIDES_MM, sy / 2)) if corner else (sx / 2, sy / 2)
    return left, front, sx - left, sy - front


def stock_frame(setup: dict) -> dict:
    st = setup["stock"]
    if st.get("mode") != "model":
        return {"x0": 0.0, "y0": 0.0, "x": float(st["x"]), "y": float(st["y"]), "z": float(st["z"]), "top": 0.0}
    from studioapi.draft import bounds
    bs = [b for b in (bounds(f) for f in setup["features"] if not f.get("suppressed")) if b]
    b = (min(v[0] for v in bs), min(v[1] for v in bs), max(v[2] for v in bs), max(v[3] for v in bs)) if bs else (0, 0, st["x"], st["y"])
    left, front, right, back = blank_margins(st, b[2] - b[0], b[3] - b[1])
    top = float(st.get("top") or 0)
    return {"x0": b[0] - left, "y0": b[1] - front, "x": b[2] - b[0] + left + right, "y": b[3] - b[1] + front + back,
            "z": float(st["z"]) + top + float(st.get("bottom") or 0), "top": top}


def setup_spec(setup: dict, tools: list[str], machine: str | None = None) -> dict:
    fr = stock_frame(setup)
    hs = setup.get("heights") or {"clearance": 5, "retract": 2}
    feats = []
    for f in setup["features"]:
        if f.get("suppressed") or f["kind"] not in _SOLVER:
            continue
        it = f.get("intent") or {}
        intent = {"tolerance_mm": it.get("tolerance_mm", 0.05),
                  "finish": {"ra_um": it["ra_um"]} if it.get("ra_um") else _FINISH.get(it.get("finish"), "standard"),
                  "priority": _PRI.get(it.get("priority"), "balanced")}
        geo = _shift(f["geometry"], -fr["x0"], -fr["y0"])
        if f["kind"] == "face" and not (geo.get("rect") or geo.get("polygon")):
            geo = {**geo, "rect": [0, 0, fr["x"], fr["y"]]}
        feats.append({"id": f["id"], "kind": _SOLVER[f["kind"]], "geometry": geo,
                      "depth": round(f["depth"] + (0 if f["kind"] == "face" else fr["top"]), 4), "intent": intent,
                      "heights": {"clearance_mm": hs.get("clearance", 5), "retract_mm": hs.get("retract", 2)},
                      "linking": {"ramp": "helix", "lead": "arc", "retract": "minimum"}})
    out = {"name": setup["name"], "machine": machine or setup.get("machine"),
           "stock": {"x": round(fr["x"], 3), "y": round(fr["y"], 3), "z": round(fr["z"], 3), "material": setup["stock"]["material"]},
           "tools": list(tools), "features": feats}
    if setup.get("stack"):
        out["stack"] = setup["stack"]
    return out
