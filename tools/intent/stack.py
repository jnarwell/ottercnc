"""What is under and around the part, and how a cut that reaches the stock bottom changes with it.

The job spec carries it as "stack" (Studio keeps it on the setup, with its version):

    {"version": 1,
     "under": "auto" | "spoilboard" | "sheet" | "plate" | "parallels" | "open",
     "layer": {"material": "mdf", "thickness_mm": 6.0},  what lies under the stock (spoilboard,
                                                          sacrificial sheet or fixture plate)
     "into_mm": 0.5,          under "sheet": how far a through-cut goes into the sheet
     "through": "skin" | "tabs" | "onion",   under "spoilboard": the person's choice
     "parallels": [{"y0", "y1", "height_mm"}],  under "parallels": stock mm, each runs along X
     "hold": "clamps" | "vise" | "screws" | "tape" | "vacuum",
     "above_jaws_mm": 0.0,    hold "vise": how far the stock top stands above the jaw tops
                              (jaws on the stock's front and back faces)
     "around": [{"kind": "clamp" | "screw", "rect": [x0, y0, x1, y1]}],   stock mm; no cut enters
     "fixture": {"kind": "softjaws" | "plate", "top_mm": 30.0,   the workholding OtterCNC designed
                 "outer": [x0, y0, x1, y1], "pocket": [[x, y], ...] or [[[x, y], ...], ...]}}  (intent/fixture.py):
                              one pocket polygon, or one per piece the part stands on; the jaws or
                              plate fill `outer` less the pocket the part sits in, up to top_mm below the
                              stock top; no cut goes into them

"auto" is the machine kind's default: a router has its spoilboard and leaves the skin; a mill
holds the stock in a vise on two parallels at the front and back. A job spec with no stack at
all plans exactly as before the stack existed (a router: the skin; a mill: 0.25 mm below the
stock everywhere): old jobs load and plan unchanged.

A through-feature is a profile, bore, pocket or slot as deep as the stock. What each case does,
and where the rule comes from, is in RULES; every plan says it per feature in one line.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

VERSION = 1
UNDER = ("auto", "spoilboard", "sheet", "plate", "parallels", "open")
HOLD = ("clamps", "vise", "screws", "tape", "vacuum")
THROUGH = ("skin", "tabs", "onion")
AROUND = ("clamp", "screw")
THROUGH_KINDS = ("profile", "bore", "pocket", "slot")
EPS = 1e-6

# ---------------------------------------------------------------- the numbers, with their sources
LAGUNA_THROUGH = ("Laguna Tools, 'Flycut your spoilboard': \"When you do through cuts on your CNC you should only "
                  "cut .020” beyond the thickness of the material\" (info.lagunatools.com/flycut-your-spoilboard)")
LAGUNA_ONION = ("Laguna Tools, 'Onion skinning for small parts': cut depth .020\" less than the material, leaving "
                "a paper-thin skin (info.lagunatools.com/onion-skinning-for-small-parts-on-your-cnc)")
VECTRIC_LAST = ("Vectric 2D Profile, Separate last pass: \"all but the last pass will be undercut by the specified "
                "allowance\", \"just a thin skin of material to be cut away\" "
                "(docs.vectric.com/docs/V12.5/Aspire/ENU/Help/form/uiProfileMachineForm/index.html)")
VECTRIC_TABS = ("Vectric 2D Profile: \"Tab thickness is measured from the bottom of the CUT DEPTH, not the Material "
                "bottom\" (same page)")
FUSION_TABS = ("Autodesk Fusion 2D Contour reference: tabs hold the workpiece while the material around it is cut "
               "away (help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/GUID75B6821B-DE26-4E3B-AF10-4A54131CD9E4.htm)")
WOODWEB_FEED = ("WOODWEB 'Making the Best of an Underpowered Vacuum': a shop runs \"a 50% reduction in feed-rate "
                "for the last pass\"; a reply says it \"may not be optimal\" "
                "(woodweb.com/knowledge_base/Making_the_Best_of_an_Underpowered_Vacuum.html). A forum practice, "
                "unverified: no test here measures it")
HAAS_PARALLELS = ("Haas thin parallel sets (09-0553): for when toolpaths would collide with thicker parallels, such "
                  "as through-holes and slots near the part's edges (haascnc.com/haas-tooling/mill_workholding/"
                  "vise_parallels/09-0553.html; the page refuses automated reads, quoted from its search listing)")
HAAS_PARALLEL_SET = ("Haas 09-0087 hard steel parallel set, 1/8\" wide, 1/2\" to 1-5/8\" tall "
                     "(haascnc.com/haas-tooling/mill_workholding/vise_parallels/09-0087.html)")
CARBIDE_TAPE = ("Carbide 3D community, 'Help preventing pieces flying and tabs': with tape and good coverage a "
                "through-cut needs no tabs (community.carbide3d.com/t/help-preventing-pieces-flying-and-tabs/34208)")

SHEET_INTO_MM = 0.5        # .020 in (0.508 mm), rounded: LAGUNA_THROUGH
BREAK_MM = 0.5             # the same figure where nothing is under the cut
SKIN_MM = 0.5              # .020 in skin: LAGUNA_ONION
HOLD_LAST_MM = 0.5         # the thin last pass under tape or vacuum: the same skin, VECTRIC_LAST
HOLD_FEED_SCALE = 0.5      # WOODWEB_FEED (unverified)
LEGACY_MILL_MM = 0.25      # solve.BREAKTHROUGH_MM: the rule before the stack (uncited, kept for old jobs)
PARALLEL_W_MM = 3.175      # 1/8 in: HAAS_PARALLEL_SET
PARALLEL_H_MM = 12.7       # 1/2 in, the shortest pair of that set
DEFAULT_TABS = 4           # spec.py's profile default

RULES = {
    "sheet": {"text": f"through-cuts go {SHEET_INTO_MM:g} mm into the sacrificial sheet", "source": LAGUNA_THROUGH},
    "skin": {"text": "through-cuts stop at the stock bottom and leave a thin skin to cut by hand",
             "source": "OtterCNC's router default (decided by the owner); spares the spoilboard"},
    "tabs": {"text": "through-cuts go to the stock bottom with tabs holding the part", "source": FUSION_TABS},
    "onion": {"text": f"the cut stops {SKIN_MM:g} mm above the stock bottom; one final pass at the bottom runs after "
                      "every other cut", "source": f"{LAGUNA_ONION}; {VECTRIC_LAST}"},
    "plate": {"text": "through-cuts stop at the stock bottom: the fixture plate is never cut",
              "source": "no source needed: the plate is not to be cut"},
    "parallels": {"text": f"through-cuts go {BREAK_MM:g} mm below the stock between the parallels and never reach "
                          "a parallel; a through-cut over one is refused with where to move it",
                  "source": f"{HAAS_PARALLELS}; depth: {LAGUNA_THROUGH}"},
    "open": {"text": f"through-cuts go {BREAK_MM:g} mm below the stock; a part cut free comes loose, so tabs are offered",
             "source": f"{LAGUNA_THROUGH}; {FUSION_TABS}"},
    "hold": {"text": f"under tape or vacuum the last {HOLD_LAST_MM:g} mm of a through-cut is its own pass at "
                     f"{HOLD_FEED_SCALE:.0%} feed, so the part stays held", "source": f"{VECTRIC_LAST}; {WOODWEB_FEED}"},
    "tab_height": {"text": "tabs stand their height above the stock bottom, wherever the cut ends", "source": VECTRIC_TABS},
    "fixture": {"text": "in soft jaws or a fixture plate OtterCNC designed, no cut goes into the jaws or the plate around "
                        "the part, below their top", "source": "no source needed: the fixture is not to be cut"},
}
FIXTURE = ("softjaws", "plate")


class StackError(ValueError):
    pass


@dataclass(frozen=True)
class Stack:
    under: str = "spoilboard"
    hold: str = "clamps"
    through: str = "skin"
    layer_material: str | None = None
    layer_mm: float | None = None
    into_mm: float = SHEET_INTO_MM
    parallels: tuple = ()          # ((y0, y1, height_mm), ...)
    above_jaws_mm: float = 0.0
    around: tuple = ()             # ((kind, (x0, y0, x1, y1)), ...)
    version: int = VERSION
    fixture: tuple | None = None   # (kind, top_mm, (x0, y0, x1, y1), ((x, y), ...)) or None

    def below_mm(self) -> float:
        """How far below the stock bottom a cut may go with this stack."""
        if self.under == "sheet":
            return self.into_mm
        if self.under in ("parallels", "open", "auto"):  # auto: a mill's default is parallels
            return BREAK_MM
        return 0.0


def _num(v, what: str, lo: float, hi: float) -> float:
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not lo <= v <= hi:
        raise StackError(f"stack.{what} must be a number in [{lo:g}, {hi:g}] mm")
    return float(v)


def from_dict(d, stock: dict) -> Stack | None:
    """The spec's stack, checked; None when the spec has none (an old job)."""
    if d is None:
        return None
    if not isinstance(d, dict):
        raise StackError("stack must be an object")
    extra = set(d) - {"version", "under", "layer", "into_mm", "through", "parallels", "hold", "above_jaws_mm", "around", "fixture"}
    if extra:
        raise StackError(f"unknown stack field(s): {', '.join(sorted(extra))}")
    ver = d.get("version", VERSION)
    if ver != VERSION:
        raise StackError(f"stack.version {ver!r} is not a known stack version ({VERSION})")
    under = d.get("under", "auto")
    if under not in UNDER:
        raise StackError(f"stack.under {under!r} not in {UNDER}")
    hold = d.get("hold", "clamps")
    if hold not in HOLD:
        raise StackError(f"stack.hold {hold!r} not in {HOLD}")
    through = d.get("through", "skin")
    if through not in THROUGH:
        raise StackError(f"stack.through {through!r} not in {THROUGH}")
    lay = d.get("layer") or {}
    if not isinstance(lay, dict) or set(lay) - {"material", "thickness_mm"}:
        raise StackError("stack.layer is {material, thickness_mm}")
    lmm = None if lay.get("thickness_mm") is None else _num(lay["thickness_mm"], "layer.thickness_mm", 0.1, 500)
    lmat = None if lay.get("material") is None else str(lay["material"])[:40]
    into = _num(d.get("into_mm", SHEET_INTO_MM), "into_mm", 0.05, 25)
    if under == "sheet":
        if lmm is None:
            raise StackError("stack: a sacrificial sheet needs layer.thickness_mm")
        if into >= lmm:
            raise StackError(f"stack.into_mm {into:g} must be less than the sheet's {lmm:g} mm")
    pars = []
    for i, p in enumerate(d.get("parallels") or []):
        if not isinstance(p, dict) or set(p) - {"y0", "y1", "height_mm"}:
            raise StackError(f"stack.parallels[{i}] is {{y0, y1, height_mm}}")
        y0, y1 = _num(p.get("y0"), f"parallels[{i}].y0", -500, 5000), _num(p.get("y1"), f"parallels[{i}].y1", -500, 5000)
        if y1 <= y0:
            raise StackError(f"stack.parallels[{i}]: y1 must be more than y0")
        pars.append((y0, y1, _num(p.get("height_mm", PARALLEL_H_MM), f"parallels[{i}].height_mm", 1, 300)))
    if under == "parallels" and not pars:
        raise StackError("stack: parallels under the stock need at least one parallel")
    jaws = _num(d.get("above_jaws_mm", 0.0), "above_jaws_mm", 0, 500)
    around = []
    for i, a in enumerate(d.get("around") or []):
        if not isinstance(a, dict) or a.get("kind") not in AROUND or not isinstance(a.get("rect"), (list, tuple)) \
                or len(a["rect"]) != 4:
            raise StackError(f"stack.around[{i}] is {{kind: {'|'.join(AROUND)}, rect: [x0, y0, x1, y1]}}")
        r = tuple(_num(v, f"around[{i}].rect", -5000, 5000) for v in a["rect"])
        if r[2] <= r[0] or r[3] <= r[1]:
            raise StackError(f"stack.around[{i}].rect must have x1 > x0 and y1 > y0")
        around.append((a["kind"], r))
    fx = None
    if d.get("fixture") is not None:
        x = d["fixture"]
        if not isinstance(x, dict) or x.get("kind") not in FIXTURE or set(x) - {"kind", "top_mm", "outer", "pocket"}:
            raise StackError(f"stack.fixture is {{kind: {'|'.join(FIXTURE)}, top_mm, outer, pocket}}")
        top = _num(x.get("top_mm"), "fixture.top_mm", 0, 500)
        o = x.get("outer")
        if not isinstance(o, (list, tuple)) or len(o) != 4:
            raise StackError("stack.fixture.outer is [x0, y0, x1, y1]")
        o = tuple(_num(v, "fixture.outer", -5000, 5000) for v in o)
        pk = x.get("pocket")
        # one polygon, or one per piece of a part that stands on more than one (two legs: two pockets)
        multi = isinstance(pk, (list, tuple)) and bool(pk) and isinstance(pk[0], (list, tuple)) and bool(pk[0]) \
            and isinstance(pk[0][0], (list, tuple))
        polys = list(pk) if multi else [pk]
        if not 1 <= len(polys) <= 50 or any(
                not isinstance(p, (list, tuple)) or not 3 <= len(p) <= 5000 or
                any(not isinstance(q, (list, tuple)) or len(q) != 2 for q in p) for p in polys):
            raise StackError("stack.fixture.pocket is a polygon [[x, y], ...] of 3 or more points, or a list of them")
        pts = tuple(tuple((_num(a, "fixture.pocket", -5000, 5000), _num(b, "fixture.pocket", -5000, 5000)) for a, b in p)
                    for p in polys)
        fx = (x["kind"], top, o, pts if multi else pts[0])
    return Stack(under, hold, through, lmat, lmm, into, tuple(pars), jaws, tuple(around), VERSION, fx)


def _pocket_polys(pk) -> list:
    """The fixture pocket as a list of polygons, whether it is stored as one or as several."""
    return list(pk) if pk and isinstance(pk[0][0], (list, tuple)) else [pk]


def _pocket_list(pk):
    polys = [[list(q) for q in p] for p in _pocket_polys(pk)]
    return polys if len(polys) > 1 or (pk and isinstance(pk[0][0], (list, tuple))) else polys[0]


def to_dict(s: Stack) -> dict:
    out = {"version": s.version, "under": s.under, "hold": s.hold, "through": s.through, "into_mm": s.into_mm,
           "above_jaws_mm": s.above_jaws_mm,
           "parallels": [{"y0": a, "y1": b, "height_mm": h} for a, b, h in s.parallels],
           "around": [{"kind": k, "rect": list(r)} for k, r in s.around]}
    if s.layer_mm is not None or s.layer_material is not None:
        out["layer"] = {"material": s.layer_material, "thickness_mm": s.layer_mm}
    if s.fixture is not None:
        k, top, o, pk = s.fixture
        out["fixture"] = {"kind": k, "top_mm": top, "outer": list(o), "pocket": _pocket_list(pk)}
    return out


def default_for(kind: str, stock: dict) -> Stack:
    """The beginner's default: a router's spoilboard (the skin is left), a mill's vise on two
    1/8 in parallels flush with the stock's front and back faces."""
    if kind == "mill":
        y = float(stock["y"])
        w = min(PARALLEL_W_MM, y / 4)
        return Stack("parallels", "vise", "skin", None, None, SHEET_INTO_MM,
                     ((0.0, w, PARALLEL_H_MM), (y - w, y, PARALLEL_H_MM)), 0.0, ())
    return Stack("spoilboard", "clamps", "skin", "mdf", None)


def resolve(s: Stack | None, kind: str, stock: dict) -> Stack | None:
    return default_for(kind, stock) if s is not None and s.under == "auto" else s


def is_through(f, z: float) -> bool:
    return f.kind in THROUGH_KINDS and f.depth >= z - EPS


# ---------------------------------------------------------------- before the plan

@dataclass(frozen=True)
class Release:
    """How a through-profile frees the part: its last `last_mm` cut as a separate pass at
    `feed_scale` of the plan's feed, run after every other cut of its tool."""
    last_mm: float
    feed_scale: float = 1.0
    why: str = ""


@dataclass
class Prepared:
    stack: Stack | None
    lines: dict            # feature id -> one line: what the cut does at the bottom and why
    warnings: list
    release: dict          # feature id -> Release
    loose: list            # feature ids cut free with nothing holding them (tabs offered)


def _tabs(f) -> dict:
    return dict((f.options or {}).get("tabs") or {})


def _with_depth(f, depth: float):
    """The feature at a new depth; a profile's tabs keep their height above the stock bottom
    (VECTRIC_TABS: tab height counts from the bottom of the cut)."""
    if f.kind != "profile" or abs(depth - f.depth) < EPS:
        return replace(f, depth=depth)
    t = _tabs(f)
    if t.get("count"):
        t["height"] = round(float(t["height"]) + (depth - f.depth), 4)
    return replace(f, depth=depth, options={**f.options, "tabs": t})


def prepare(spec, kind: str):
    """(spec with through-depths set by the stack, Prepared). Idempotent: preparing the spec it
    returns gives it back unchanged, so a plan solved again from its own job_spec is the same."""
    from intent.spec import JobSpec  # noqa: F401  (type only)
    z = float(spec.stock["z"])
    st = resolve(spec.stack, kind, spec.stock)
    lines, warns, release, loose = {}, [], {}, []
    feats = []
    zt = f"{z:g} mm"
    for f in spec.features:
        if not is_through(f, z):
            feats.append(f)
            continue
        name = f.id
        if st is None:  # an old job: the rule it was planned with
            if kind == "mill" and f.kind == "profile" and f.depth < z + LEGACY_MILL_MM:
                f = replace(f, depth=z + LEGACY_MILL_MM)
            if kind == "mill" and f.kind == "profile":
                lines[name] = (f"goes {f.depth - z:.2f} mm below the stock ({zt}): no stack described, the old mill "
                               "rule")
            else:
                lines[name] = (f"stops at the stock bottom ({zt}) and leaves a thin skin: no stack described, read as "
                               "a bare spoilboard")
            feats.append(f)
            continue
        u = st.under
        if u == "sheet":
            f = _with_depth(f, z + st.into_mm)
            lay = f"{st.layer_mm:g} mm{(' ' + st.layer_material) if st.layer_material else ''}"
            lines[name] = f"through-cut {st.into_mm:g} mm into the sacrificial sheet ({lay})"
        elif u == "plate":
            if f.depth > z:
                f = _with_depth(f, z)
            lines[name] = "stops at the stock bottom: a fixture plate is under it, so a thin skin is left"
        elif u in ("parallels", "open"):
            f = _with_depth(f, z + BREAK_MM)
            lines[name] = (f"goes {BREAK_MM:g} mm below the stock " +
                           ("between the parallels" if u == "parallels" else "into the open space under it"))
            if f.kind == "profile" and not _tabs(f).get("count"):
                loose.append(name)
                lines[name] += "; the part comes loose when it breaks through (no tabs)"
                warns.append(f"{name}: nothing is under it, so the part comes loose when the cut breaks through: "
                             f"add tabs to hold it")
        else:  # bare spoilboard: the person's choice; the skin is the default
            ch = st.through
            if f.kind != "profile" or ch == "skin":
                past = f.depth - z
                lines[name] = (f"goes {past:.2f} mm into the spoilboard, as set on the feature" if past > EPS else
                               f"stops at the stock bottom ({zt}) and leaves a thin skin to cut by hand (bare spoilboard)")
            elif ch == "tabs":
                t = _tabs(f)
                if not t.get("count"):
                    t["count"] = DEFAULT_TABS
                    f = replace(f, options={**f.options, "tabs": t})
                lines[name] = (f"cut to the stock bottom, held by {t['count']} tabs {float(t['height']):g} mm tall "
                               "(bare spoilboard)")
            else:  # onion
                t = _tabs(f)
                if t.get("count"):
                    f = replace(f, options={**f.options, "tabs": {**t, "count": 0}})
                skin = min(SKIN_MM, f.depth / 2)
                release[name] = Release(skin, 1.0, "onion")
                lines[name] = (f"cut to {skin:g} mm above the stock bottom, then one final pass to the bottom after "
                               "every other cut (onion skin, bare spoilboard)")
        if f.kind == "profile" and st.hold in ("tape", "vacuum"):
            r = release.get(name)
            last = r.last_mm if r else min(HOLD_LAST_MM, f.depth / 2)
            release[name] = Release(last, HOLD_FEED_SCALE, "hold")
            lines[name] += (f"; the last {last:g} mm is its own pass at {HOLD_FEED_SCALE:.0%} feed so the {st.hold} "
                            "keeps holding the part")
        feats.append(f)
    out = replace(spec, features=tuple(feats), stack=st)
    return out, Prepared(st, lines, warns, release, loose)


# ---------------------------------------------------------------- after the plan

def _intervals_free(lo: float, hi: float, used: list[tuple[float, float]]) -> list[tuple[float, float]]:
    free, at = [], lo
    for a, b in sorted(used):
        if a > at:
            free.append((at, min(a, hi)))
        at = max(at, b)
    if at < hi:
        free.append((at, hi))
    return [(a, b) for a, b in free if b > a]


PARALLEL_GAP_MM = 1.0      # room left between a moved parallel and the cut: OtterCNC's choice, unverified


def _move_parallels(st: Stack, deep_y: list[tuple[float, float]], ymax: float) -> str:
    """Where each parallel could go: the free band under the stock nearest to it, PARALLEL_GAP_MM
    clear of every through-cut and of the parallels already placed, rounded to 0.1 mm away from
    the cuts."""
    g = PARALLEL_GAP_MM

    def bands(used):
        return [(math.ceil((a + (g if a > EPS else 0)) * 10) / 10, math.floor((b - (g if b < ymax - EPS else 0)) * 10) / 10)
                for a, b in _intervals_free(0.0, ymax, used)]

    used, spots = list(deep_y), []
    for y0, y1, _h in sorted(st.parallels):
        w = y1 - y0
        fits = [(a, b) for a, b in bands(used) if b - a >= w - EPS]
        if not fits:
            if spots:
                return (f"move the parallels to {' and '.join(spots)}; there is no room clear of the through-cuts "
                        f"for {len(st.parallels) - len(spots)} more: use fewer or thinner parallels, or a sacrificial sheet")
            return ("no band under the stock is clear of the through-cuts for a parallel this wide: use thin "
                    "parallels or a sacrificial sheet under the stock")
        a, b = min(fits, key=lambda ab: min(abs(ab[0] - y0), abs(ab[1] - w - y0)))
        ny = a if abs(a - y0) <= abs(b - w - y0) else b - w
        spots.append(f"Y {ny:.1f} mm to {ny + w:.1f} mm")
        used.append((ny, ny + w))
    return f"move the parallels to {' and '.join(spots)}, clear of the through-cuts"


def check(st: Stack | None, spec, jobs) -> tuple[list[str], list[str]]:
    """(errors, warnings) from the moves against the stack: a parallel under a cut that reaches
    the stock bottom, a cut below the jaw tops past the stock's front or back face, a move
    over a clamp or a screw."""
    if st is None:
        return [], []
    errs: list[str] = []
    z = float(spec.stock["z"])
    ymax = float(spec.stock["y"])
    if st.under == "parallels":
        hit, deep = {}, []
        for tj in jobs:
            r = tj.tool.r
            for q in tj.ops:
                for m in q.op.moves:
                    if m[2] > -z + EPS:
                        continue
                    lo, hi = m[1] - r, m[1] + r
                    deep.append((lo, hi))
                    for k, (y0, y1, _h) in enumerate(st.parallels):
                        if lo < y1 - EPS and hi > y0 + EPS:
                            hit.setdefault(q.feature.id, set()).add(k)
        if hit and st.fixture is not None and st.fixture[0] == "softjaws":
            # the "parallels" are the ledges of jaws OtterCNC designed: nothing to move, the cut has to come off them
            for fid, ks in hit.items():
                which = ", ".join(f"Y {st.parallels[k][0]:.2f} mm to {st.parallels[k][1]:.2f} mm" for k in sorted(ks))
                errs.append(f"{fid}: goes through the part over the soft jaws' ledge at {which} (the part sits on the ledge "
                            "and can lie its clearance either way in the pocket): the cut would go into the jaw. Move the "
                            "feature in from the part's face, or hold this setup another way")
        elif hit:
            fix = _move_parallels(st, deep, ymax)
            for fid, ks in hit.items():
                which = ", ".join(f"Y {st.parallels[k][0]:.1f} mm to {st.parallels[k][1]:.1f} mm" for k in sorted(ks))
                errs.append(f"{fid}: reaches the stock bottom over the parallel at {which}: {fix}")
    if st.hold == "vise":
        jaw = -st.above_jaws_mm
        for tj in jobs:
            r = tj.tool.r
            for q in tj.ops:
                bad = next((m for m in q.op.moves if m[2] < jaw - EPS and (m[1] - r < -EPS or m[1] + r > ymax + EPS)), None)
                if bad is not None:
                    face = "front" if bad[1] - r < 0 else "back"
                    errs.append(f"{q.feature.id}: cuts past the stock's {face} face {(-bad[2]):.2f} mm down, where the "
                                f"vise jaw is (the stock stands {st.above_jaws_mm:g} mm above the jaws): stand it "
                                "higher in the vise or keep the cut inside the stock")
                    break
    if st.fixture is not None:
        from shapely.geometry import LineString, Point, Polygon, box
        from shapely.ops import unary_union
        k, top, o, pk = st.fixture
        body = box(*o).difference(unary_union([Polygon(p).buffer(0) for p in _pocket_polys(pk)]))
        what = "soft jaws" if k == "softjaws" else "fixture plate"
        for tj in jobs:
            r = tj.tool.r
            for q in tj.ops:
                mv = q.op.moves
                for a, b in zip(mv, mv[1:]):
                    if min(a[2], b[2]) >= -top - EPS:
                        continue
                    seg = LineString([a[:2], b[:2]]) if math.dist(a[:2], b[:2]) > 1e-9 else Point(b[:2])
                    if seg.buffer(r).intersects(body):
                        errs.append(f"{q.feature.id}: cuts into the {what} near X{b[0]:.1f} Y{b[1]:.1f}, "
                                    f"{-min(a[2], b[2]):.2f} mm down (their top is {top:g} mm below the part's top): "
                                    "keep the cut inside the part")
                        break
                else:
                    continue
                break
    if st.around:
        import numpy as np
        import shapely
        from shapely.geometry import box
        boxes = [(k, box(*r)) for k, r in st.around]
        for tj in jobs:
            xy = np.array([m[:2] for m in tj.moves()], float)
            if len(xy) < 2:
                continue
            # every move at once: one at a time was 40 % of the planning time of a V-carved logo
            legs = shapely.linestrings(np.stack([xy[:-1], xy[1:]], 1))
            hits = []
            for i, (k, bx) in enumerate(boxes):
                over = np.flatnonzero(shapely.distance(legs, bx) <= tj.tool.r)
                if len(over):
                    hits.append((int(over[0]), i, k))
            for n, i, k in sorted(hits):
                nth = sum(1 for kk, _ in boxes[:i + 1] if kk == k)  # clamp 1, clamp 2, screw 1: as Setup names them
                errs.append(f"{tj.name}: the toolpath runs over {k} {nth} near X{xy[n + 1][0]:.1f} Y{xy[n + 1][1]:.1f}: "
                            f"move the {k} or the part")
    return errs, []


def explain(st: Stack | None, kind: str) -> dict:
    """The stack the plan used, in data: what it is, the rule for each case and its source."""
    return {"stack": to_dict(st) if st else None, "machine_kind": kind, "legacy": st is None,
            "rules": RULES}
