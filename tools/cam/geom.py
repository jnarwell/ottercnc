"""2D shapes for the CAM: text from a real font, artwork from SVG, both as shapely
geometry in millimetres (y up). Everything downstream works on these."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from shapely import affinity
from shapely.geometry import MultiPolygon, Polygon, box
from shapely.ops import unary_union

_ASSETS = Path(__file__).resolve().parent / "fonts"
# the letters a text feature can be cut in: key -> (file, face number, weight on a variable font). Licences beside them.
FONTS = {"sans": ("DejaVuSans-Bold.ttf", 0, None), "serif": ("DejaVuSerif-Bold.ttf", 0, None),
         "typewriter": ("DejaVuSansMono-Bold.ttf", 0, None), "condensed": ("Oswald.ttf", 0, 600),
         "handwritten": ("ArchitectsDaughter.ttf", 0, None)}
BOLD_FONT = (str(_ASSETS / "DejaVuSans-Bold.ttf"), 0)  # bundled, Bitstream Vera licence (fonts/LICENSE_DEJAVU)
MARK = _ASSETS / "otter-mark.svg"  # the OtterCNC mark
CURVE_STEPS = 12  # line segments per Bezier curve; well under 0.01 mm at plate sizes


def _bezier(p0, p1, p2, p3=None, n=CURVE_STEPS):
    pts = []
    for i in range(1, n + 1):
        t = i / n
        if p3 is None:  # quadratic
            x = (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0]
            y = (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1]
        else:
            a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
            x = a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0]
            y = a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]
        pts.append((x, y))
    return pts


def _even_odd(rings: list[list[tuple[float, float]]]):
    """Closed rings -> filled area by the even-odd rule (holes in letters, logo cut-outs)."""
    area = None
    for r in rings:
        if len(r) < 3:
            continue
        p = Polygon(r).buffer(0)
        if p.is_empty:
            continue
        area = p if area is None else area.symmetric_difference(p)
    return area if area is not None else Polygon()


class _Pen:
    """fontTools pen collecting closed contours as point lists. Composite glyphs (accented letters
    such as é = e + ´, fractions, symbols) draw each component through its transform; a
    component's filled area is kept apart (`parts`) so overlapping components union, not cancel."""

    def __init__(self, glyphs=None):
        self.rings, self.cur, self.pt, self.parts, self.glyphs = [], [], (0.0, 0.0), [], glyphs

    def moveTo(self, p):
        self.cur, self.pt = [p], p

    def lineTo(self, p):
        self.cur.append(p)
        self.pt = p

    def qCurveTo(self, *pts):
        # TrueType: implied on-curve points between consecutive off-curve points
        off, end = list(pts[:-1]), pts[-1]
        start = self.pt
        for i, c in enumerate(off):
            nxt = end if i == len(off) - 1 else ((c[0] + off[i + 1][0]) / 2, (c[1] + off[i + 1][1]) / 2)
            self.cur += _bezier(start, c, nxt)
            start = nxt
        self.pt = end

    def curveTo(self, c1, c2, p):
        self.cur += _bezier(self.pt, c1, c2, p)
        self.pt = p

    def closePath(self):
        if self.cur:
            self.rings.append(self.cur)
        self.cur = []

    endPath = closePath

    def addComponent(self, name, transform):
        from fontTools.pens.transformPen import TransformPen
        sub = _Pen(self.glyphs)
        self.glyphs[name].draw(TransformPen(sub, transform))
        self.parts.append(sub.area())

    def area(self):
        """The glyph's filled area: its own contours (even-odd) and its components."""
        a = _even_odd(self.rings)
        return unary_union([a, *self.parts]) if self.parts else a


def text(s: str, cap_height_mm: float, font=BOLD_FONT, tracking: float = 0.0):
    """Filled outline of `s`, baseline at y=0, starting at x=0, capitals `cap_height_mm` tall.
    font: a key of FONTS, or (file, face number)."""
    from fontTools.ttLib import TTFont
    weight = None
    if isinstance(font, str):
        name, face, weight = FONTS[font]
        font = (str(_ASSETS / name), face)
    f = TTFont(font[0], fontNumber=font[1])
    gs, cmap = f.getGlyphSet(location={"wght": weight} if weight else None), f.getBestCmap()
    cap = getattr(f["OS/2"], "sCapHeight", 0) or f["head"].unitsPerEm * 0.7
    k = cap_height_mm / cap
    x, shapes = 0.0, []
    for ch in s:
        name = cmap.get(ord(ch))
        if name is None:
            raise ValueError(f"the font has no letter for {ch!r}, so it cannot be cut: leave it out of the text")
        pen = _Pen(gs)
        gs[name].draw(pen)
        g = pen.area()
        if not g.is_empty:
            shapes.append(affinity.translate(g, x, 0))
        x += gs[name].width + tracking / k
    out = unary_union(shapes) if shapes else Polygon()
    return affinity.scale(out, k, k, origin=(0, 0))


def svg_art(path: Path = MARK, height_mm: float = 50.0, layered: bool = False):
    """Filled area of an SVG's paths (even-odd per path, union across paths), y up,
    scaled to `height_mm` tall, lower-left at the origin.

    layered=True reads the SVG the way it is painted: the first shape is the background and is
    not cut, later shapes in the background's colour are removed, and every other shape is added.
    That turns a logo drawn as light art on a dark tile into just the art."""
    from svgelements import SVG, Close, CubicBezier, Line, Move, QuadraticBezier, Path as SPath, Shape
    doc = SVG.parse(str(path))
    shapes = [SPath(el) if not isinstance(el, SPath) else el for el in doc.elements() if isinstance(el, Shape)]
    if layered:
        return fit(affinity.scale(_painted(shapes), 1, -1, origin=(0, 0)), height=height_mm)
    parts = []
    for el in shapes:
        a = _shape_area(el)
        if not a.is_empty:
            parts.append(a)
    art = unary_union(parts)
    art = affinity.scale(art, 1, -1, origin=(0, 0))  # SVG y points down
    return fit(art, height=height_mm)


def _painted(shapes):
    """Painter's order: skip the background, add art, remove anything in the background colour."""
    if not shapes:
        return MultiPolygon()
    bg = str(shapes[0].fill).lower()
    art = Polygon()
    for el in shapes[1:]:
        a = _shape_area(el)
        art = art.difference(a) if str(el.fill).lower() == bg else art.union(a)
    return art


def _shape_area(el):
    """One SVG path's filled area, even-odd."""
    from svgelements import Close, CubicBezier, Line, Move, QuadraticBezier
    if True:
        rings, cur = [], []
        for seg in el:
            if isinstance(seg, Move):
                if len(cur) > 2:
                    rings.append(cur)
                cur = [(seg.end.x, seg.end.y)]
            elif isinstance(seg, Line):
                cur.append((seg.end.x, seg.end.y))
            elif isinstance(seg, QuadraticBezier):
                cur += _bezier((seg.start.x, seg.start.y), (seg.control.x, seg.control.y), (seg.end.x, seg.end.y))
            elif isinstance(seg, CubicBezier):
                cur += _bezier((seg.start.x, seg.start.y), (seg.control1.x, seg.control1.y),
                               (seg.control2.x, seg.control2.y), (seg.end.x, seg.end.y))
            elif isinstance(seg, Close):
                if len(cur) > 2:
                    rings.append(cur)
                cur = []
            elif hasattr(seg, "point"):  # arcs: sample them
                cur += [(p.x, p.y) for p in (seg.point(i / CURVE_STEPS) for i in range(1, CURVE_STEPS + 1))]
        if len(cur) > 2:
            rings.append(cur)
        return _even_odd(rings)


def fit(g, height: float | None = None, width: float | None = None):
    """Scale uniformly to a height or width; move the lower-left of its bounds to (0, 0)."""
    x0, y0, x1, y1 = g.bounds
    k = height / (y1 - y0) if height else width / (x1 - x0)
    g = affinity.scale(g, k, k, origin=(x0, y0))
    return affinity.translate(g, -x0, -y0)


def place(g, cx: float, cy: float):
    """Move g so the centre of its bounds is at (cx, cy)."""
    x0, y0, x1, y1 = g.bounds
    return affinity.translate(g, cx - (x0 + x1) / 2, cy - (y0 + y1) / 2)


def polys(g) -> list[Polygon]:
    if g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    if isinstance(g, MultiPolygon):
        return list(g.geoms)
    return [p for p in getattr(g, "geoms", []) if isinstance(p, Polygon)]


@dataclass(frozen=True)
class Stock:
    """The plate, lower-left corner at work (0, 0), top face at Z 0."""
    x: float
    y: float
    z: float  # thickness
    material: str = "6061"

    def outline(self):
        return box(0, 0, self.x, self.y)
