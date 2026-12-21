"""Ready-made jobs for plate cuts: nameplates, the OtterCNC mark, and a measurable test part.
One job = one tool. `build` writes job.nc, preview.svg(.png), dfm.txt and job.json into
jobs/<date>/<name>/.

    uv run python -m cam.jobs nameplate "JAMIE MARWELL" --stock 150x40x3.175
    uv run python -m cam.jobs logo --stock 80x80x3.175
    uv run python -m cam.jobs testpart --stock 100x60x6.35
    uv run python -m cam.jobs testpair --stock 141.5x125x3.01 --depth 1.5
    uv run python -m cam.jobs nameplates --plate 100x30 --stock 220x110x3.175 --cutout
    uv run python -m cam.jobs coupon --stock 150x100x3.01 --origin 10,10
"""
from __future__ import annotations

import argparse
import json
import math
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from shapely import affinity
from shapely.geometry import box

import dataroot
from cam import dfm, gcode, geom, ops, preview
from cam.tools import TOOLS, Tool

JOBS_ROOT = dataroot.data_root(Path(__file__).resolve().parent.parent.parent) / "jobs"  # or STUDIO_DATA_ROOT
TEAM = ["JAMIE MARWELL"]
BORDER_INSET, BORDER_W = 3.0, 0.8
TEXT_MARGIN = 5.0  # from the plate edge to the text, each side
MIN_CAP = 3.0  # mm: smallest name we will carve with the V-bit
LOGO_GAP = 3.0  # mm between the mark and the text
CUTOUT_WEB = 1.5  # mm of sheet left between two plates' cutout slots


@dataclass
class Job:
    name: str
    stock: geom.Stock
    tool: Tool
    ops: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    docs: dict = field(default_factory=dict)  # extra files build() writes: {name: text}

    def moves(self):
        return [m for op in self.ops for m in op.moves]


def plate_art(name: str, w: float, h: float, sub: str = "OTTERCNC", border: bool = True,
              logo: bool = False):
    """Name in bold capitals and a smaller line under it (filled area), and the border
    centreline (closed ring, cut as one V-groove), in plate-local coordinates. With `logo`
    the OtterCNC mark sits at the left, full text height."""
    room_w, room_h = w - 2 * TEXT_MARGIN, h - 2 * TEXT_MARGIN
    x_left, mark = TEXT_MARGIN, None
    if logo:
        mark = geom.svg_art(geom.MARK, height_mm=room_h, layered=True)
        mw = mark.bounds[2] - mark.bounds[0]
        mark = affinity.translate(mark, TEXT_MARGIN, TEXT_MARGIN)
        x_left = TEXT_MARGIN + mw + LOGO_GAP
        room_w = w - TEXT_MARGIN - x_left
    cap = min(h * 0.32, 14.0)
    for _ in range(4):  # later rounds only if the block had to shrink to fit the height
        main = geom.text(name.upper(), cap)
        if main.bounds[2] - main.bounds[0] > room_w - 4:
            main = geom.fit(main, width=room_w - 4)
        small = geom.text(sub.upper(), cap * 0.45, tracking=cap * 0.15) if sub else None
        if small is not None and small.bounds[2] - small.bounds[0] > room_w - 4:
            small = geom.fit(small, width=room_w - 4)
        gap = cap * 0.35
        h_main = main.bounds[3] - main.bounds[1]
        h_small = (small.bounds[3] - small.bounds[1]) if small else 0.0
        total = h_main + (gap + h_small if small else 0.0)
        if total <= room_h:
            break
        cap *= room_h / total * 0.99
    if total > room_h or h_main < MIN_CAP:
        raise ValueError(f"plate {w}x{h} mm is too small: name would be {h_main:.1f} mm tall "
                         f"(min {MIN_CAP} mm) or does not fit inside the {TEXT_MARGIN} mm margins")
    top = h / 2 + total / 2
    cx = x_left + room_w / 2
    art = [geom.place(main, cx, top - h_main / 2)]
    if small:
        art.append(geom.place(small, cx, top - h_main - gap - h_small / 2))
    if mark is not None:
        art.append(mark)
    c = BORDER_INSET + BORDER_W / 2
    lines = [list(box(c, c, w - c, h - c).exterior.coords)] if border else []
    return ops.union(*art), lines


def _shift(lines, dx, dy):
    return [[(x + dx, y + dy) for x, y in ring] for ring in lines]


def _engrave(name: str, area, stock: geom.Stock, t: Tool, depth: float, lines=()) -> Job:
    job = Job(name, stock, t)
    if t.kind == "vee":
        full = ops.union(area, *[ops.groove(c, depth, t) for c in lines])
        job.ops.append(ops.vcarve("vcarve", full, t, depth, lines=lines))
    else:
        if lines:
            raise ValueError("border grooves need the V-bit; use border=False with a flat tool")
        job.ops.append(ops.pocket("pocket", area, t, depth))
    return job


def nameplate(name: str, stock: geom.Stock, sub: str = "OTTERCNC", depth: float = 0.4,
              tool: str = "301", border: bool = True, logo: bool = False) -> Job:
    """One plate the size of the stock."""
    area, lines = plate_art(name, stock.x, stock.y, sub, border and TOOLS[tool].kind == "vee", logo)
    return _engrave(f"nameplate-{_slug(name)}", area, stock, TOOLS[tool], depth, lines)


def layout(n: int, plate: tuple[float, float], sheet: geom.Stock, gap: float,
           margin: float) -> list[tuple[float, float]]:
    """Lower-left corners of up to n plates in a grid centred on the sheet, filled
    row by row from the top. Fewer than n if the sheet is full."""
    pw, ph = plate
    cols = int((sheet.x - 2 * margin + gap) // (pw + gap))
    rows = int((sheet.y - 2 * margin + gap) // (ph + gap))
    if cols < 1 or rows < 1:
        raise ValueError(f"a {pw}x{ph} plate does not fit on a {sheet.x}x{sheet.y} sheet "
                         f"with {margin} mm margins")
    x0 = (sheet.x - (cols * pw + (cols - 1) * gap)) / 2
    y0 = (sheet.y - (rows * ph + (rows - 1) * gap)) / 2
    spots = [(x0 + c * (pw + gap), y0 + (rows - 1 - r) * (ph + gap))
             for r in range(rows) for c in range(cols)]
    return spots[:n]


def nameplates(names: list[str], plate: tuple[float, float], sheet: geom.Stock,
               sub: str = "OTTERCNC", depth: float = 0.4, tool: str = "301", gap: float = 3.0,
               margin: float = 3.0, cutout: str | None = None, tabs: int = 4,
               logo: bool = False) -> list[Job]:
    """Plates laid out on sheets of size `sheet`: per sheet one engrave job and, with
    `cutout` (a flat tool key, e.g. "102"), one profile job with tabs. Gap and margin
    must leave room for the cutout tool between plates."""
    if cutout:
        # each plate gets its own slot with a web of sheet between neighbours, so every
        # tab ties its plate to material that stays (overlapping slots cut tabs through)
        ct = TOOLS[cutout]
        need_gap, need_margin = 2 * ct.dia + CUTOUT_WEB, ct.dia + 1.0
        if gap < need_gap or margin < need_margin:
            raise ValueError(f"gap {gap} / margin {margin} mm too small for the {ct.dia:.3f} mm "
                             f"cutout tool: need gap >= {need_gap:.2f}, margin >= {need_margin:.2f}")
    per = len(layout(10 ** 6, plate, sheet, gap, margin))
    jobs, pw, ph = [], plate[0], plate[1]
    for k in range(math.ceil(len(names) / per)):
        chunk = names[k * per:(k + 1) * per]
        spots = layout(len(chunk), plate, sheet, gap, margin)
        arts, lines = [], []
        for nm, (x, y) in zip(chunk, spots):
            a, ln = plate_art(nm, pw, ph, sub, TOOLS[tool].kind == "vee", logo)
            arts.append(affinity.translate(a, x, y))
            lines += _shift(ln, x, y)
        tag = f"nameplates-{pw:g}x{ph:g}-sheet{k + 1}"
        jobs.append(_engrave(f"{tag}-engrave", ops.union(*arts), sheet, TOOLS[tool], depth, lines))
        jobs[-1].meta = {"names": chunk, "plates": spots}
        if cutout:
            parts = [box(x, y, x + pw, y + ph) for x, y in spots]
            cj = Job(f"{tag}-cutout", sheet, TOOLS[cutout])
            cj.ops.append(ops.profile("profile", parts, TOOLS[cutout], sheet.z + 0.1, tabs=tabs))
            cj.meta = jobs[-1].meta
            jobs.append(cj)
    return jobs


def logo(stock: geom.Stock, height: float | None = None, depth: float = 0.35, tool: str = "301") -> Job:
    t = TOOLS[tool]
    h = height or min(stock.y, stock.x * 1.3) - 12
    art = geom.place(geom.svg_art(height_mm=h, layered=True), stock.x / 2, stock.y / 2)
    return _engrave("otter-mark", art, stock, t, depth)


# pin-gauge-checkable bores (mm) for a 1/8" end mill; Texalan set 0.061-0.250 in
TEST_BORES = (4.5, 5.5, 6.2)


def testpart(stock: geom.Stock, tool: str = "102", depth: float = 2.0) -> Job:
    """Measurable features: three helical bores (pin gauges), a 26 x 16 mm pocket
    (calipers/pins across), and a 3 mm boss left standing in it. Same tool for all."""
    t = TOOLS[tool]
    job = Job("testpart", stock, t)
    y0 = stock.y * 0.7
    for i, d in enumerate(TEST_BORES):
        job.ops.append(ops.bore(f"bore {d:.2f}", 12 + i * 14, y0, d, t, depth))
    pk = box(stock.x - 38, stock.y * 0.2, stock.x - 12, stock.y * 0.2 + 16)
    boss = box(stock.x - 27, stock.y * 0.2 + 6.5, stock.x - 24, stock.y * 0.2 + 9.5)
    job.ops.append(ops.pocket("pocket 26x16 with boss", pk.difference(boss), t, depth))
    return job


# ---------------------------------------------------------------- first-cuts coupon
# One coupon, two columns: #501 cuts the left one, #301 the right one (one job per tool,
# tool change by hand). Coupon-local mm, lower-left of the coupon at (0, 0); --origin puts
# that corner anywhere on the stock. Rows are ordered bottom -> top and line up across
# the columns, so a #501 groove sits beside the #301 groove of the same depth.
COUPON_W, COUPON_H = 50.0, 38.0
COUPON_COLS = {"501": 3.0, "301": 27.0}  # x of each column's left end
COUPON_LINE = 20.0  # mm
COUPON_LADDER = ((0.05, 14.0), (0.10, 18.0), (0.15, 22.0), (0.20, 26.0))  # (depth, y)
COUPON_HALF = (0.15, 32.0)  # (depth, y) of the half-feed line
COUPON_TEXT, COUPON_TEXT_H, COUPON_TEXT_DEPTH = "CNC", 6.0, 0.15
COUPON_TEXT_Y = 3.0  # baseline-ish: bottom of the letters
COUPON_TEXT_STYLE = {"501": "outline", "301": "fill"}  # fill on the #501 is ~8 min alone


def coupon_text_ops(t: Tool, x0: float, y0: float, style: str) -> ops.Op:
    """The coupon text, 6 mm capitals, centred in a COUPON_LINE-wide column at (x0, y0).
    fill = V-carve the letters (nameplate style); outline = one groove along each letter
    outline (the nameplate border's centreline style)."""
    art = geom.text(COUPON_TEXT, COUPON_TEXT_H)
    w = art.bounds[2] - art.bounds[0]
    art = affinity.translate(art, x0 + (COUPON_LINE - w) / 2 - art.bounds[0], y0 - art.bounds[1])
    name = f"{COUPON_TEXT} {COUPON_TEXT_DEPTH:g} mm ({style})"
    if style == "fill":
        return ops.vcarve(name, art, t, COUPON_TEXT_DEPTH)
    if style != "outline":
        raise ValueError(f"text style {style!r}: fill or outline")
    rings = [list(p.exterior.coords) for p in geom.polys(art)]
    rings += [list(h.coords) for p in geom.polys(art) for h in p.interiors]
    area = ops.union(*[ops.groove(r, COUPON_TEXT_DEPTH, t) for r in rings])
    return ops.vcarve(name, area, t, COUPON_TEXT_DEPTH, lines=rings)


def coupon(stock: geom.Stock, tool: str = "501", origin: tuple[float, float] = (5.0, 5.0),
           text_style: str | None = None) -> Job:
    """First-cuts test coupon, the column for `tool` (501 or 301): a depth ladder of four
    20 mm lines (0.05/0.10/0.15/0.20 mm, bottom to top), one 0.15 mm line at half the
    tool's feed, and the coupon text 6 mm tall at 0.15 mm. Same origin for both tools' jobs."""
    if tool not in COUPON_COLS:
        raise ValueError(f"coupon columns exist for tools {sorted(COUPON_COLS)}, not {tool!r}")
    ox, oy = origin
    if ox < 0 or oy < 0 or ox + COUPON_W > stock.x or oy + COUPON_H > stock.y:
        raise ValueError(f"coupon {COUPON_W:g}x{COUPON_H:g} mm at origin {ox:g},{oy:g} does not fit "
                         f"on {stock.x:g}x{stock.y:g} stock")
    t = TOOLS[tool]
    x0 = ox + COUPON_COLS[tool]
    style = text_style or COUPON_TEXT_STYLE[tool]
    job = Job(f"coupon-{tool}", stock, t)
    rows = []
    for d, y in COUPON_LADDER:
        job.ops.append(ops.vline(f"line {d:.2f} mm", (x0, oy + y), (x0 + COUPON_LINE, oy + y), t, d))
        rows.append({"what": f"line {d:.2f} mm deep", "depth": d, "feed": t.feed, "y": oy + y})
    d, y = COUPON_HALF
    slow = replace(t, feed=t.feed / 2)
    job.ops.append(ops.vline(f"line {d:.2f} mm at half feed ({slow.feed:g} mm/min)",
                             (x0, oy + y), (x0 + COUPON_LINE, oy + y), slow, d))
    rows.append({"what": f"line {d:.2f} mm deep, HALF feed", "depth": d, "feed": slow.feed, "y": oy + y})
    job.ops.append(coupon_text_ops(t, x0, oy + COUPON_TEXT_Y, style))
    rows.append({"what": f"{COUPON_TEXT} {COUPON_TEXT_H:g} mm capitals, {COUPON_TEXT_DEPTH:g} mm deep, {style}",
                 "depth": COUPON_TEXT_DEPTH, "feed": t.feed,
                 "y": oy + COUPON_TEXT_Y, "y_top": oy + COUPON_TEXT_Y + COUPON_TEXT_H})
    job.meta = {"origin": [ox, oy], "coupon_mm": [COUPON_W, COUPON_H], "text_style": style,
                "x_from": x0, "x_to": x0 + COUPON_LINE, "rows": rows}
    job.docs = {"coupon.md": coupon_map(stock, origin, text_style)}
    return job


def coupon_map(stock: geom.Stock, origin: tuple[float, float], text_style: str | None = None) -> str:
    """The coupon map, both columns, in work coordinates (stock lower-left, top face)."""
    ox, oy = origin
    out = [f"# First-cuts coupon map", "",
           f"Stock {stock.x:g} x {stock.y:g} x {stock.z:g} mm {stock.material}. Work zero: stock "
           f"lower-left corner, top face (same as every cam.jobs job). Coupon {COUPON_W:g} x "
           f"{COUPON_H:g} mm, its lower-left at X{ox:g} Y{oy:g}: it spans X{ox:g}..{ox + COUPON_W:g}, "
           f"Y{oy:g}..{oy + COUPON_H:g}.", "",
           "Two jobs, one per tool, same work zero (re-touch Z after the tool change, keep XY):", ""]
    for k, x in COUPON_COLS.items():
        out.append(f"- coupon-{k}: {TOOLS[k].name}, column X{ox + x:g}..{ox + x + COUPON_LINE:g}, "
                   f"feed {TOOLS[k].feed:g} mm/min, {COUPON_TEXT} {text_style or COUPON_TEXT_STYLE[k]}")
    out += ["", "Every line runs left to right (X+), then back at depth. Rows bottom to top:", "",
            "| Y (work) | what | #501 feed | #301 feed |", "|---|---|---|---|"]
    a, b = TOOLS["501"], TOOLS["301"]
    out.append(f"| {oy + COUPON_TEXT_Y:g}..{oy + COUPON_TEXT_Y + COUPON_TEXT_H:g} | {COUPON_TEXT}, "
               f"{COUPON_TEXT_H:g} mm capitals, {COUPON_TEXT_DEPTH:g} mm deep | {a.feed:g} | {b.feed:g} |")
    for d, y in COUPON_LADDER:
        out.append(f"| {oy + y:g} | line {d:.2f} mm deep | {a.feed:g} | {b.feed:g} |")
    d, y = COUPON_HALF
    out.append(f"| {oy + y:g} | line {d:.2f} mm deep, HALF feed (compare with Y{oy + COUPON_LADDER[2][1]:g}) "
               f"| {a.feed / 2:g} | {b.feed / 2:g} |")
    out += ["", "No depth labels are cut: the ladder is always 0.05 / 0.10 / 0.15 / 0.20 mm from "
            "the bottom up, and the lone line above the gap is the half-feed one.", "",
            "Air cut: no separate file. The job page's Air cut button runs this same job.nc "
            "with every Z raised (Air cut Z + N mm, default 10, 1..50) through tools/jobrun.py; "
            "do it once per tool at this zero before the real cut.", "",
            "Flatness: the 0.05 mm line is only as real as the plate is flat under it. If the top "
            "face varies by 0.05 mm across the column, that line will skip or fade along its "
            "length; read the ladder as depth-under-zero, not absolute depth.", ""]
    return "\n".join(out)


# compact test part (lower-left at its origin): pocket 26 x 16 with the 3 mm boss at the
# bottom, the three bores in a row above it, 10 mm apart. Footprint 27.6 x 25.6 mm.
PART_POCKET = (26.0, 16.0)
PART_BOSS = 3.0
PART_BORE_Y = 22.5
PART_BORE_X = (4.5, 14.5, 24.5)
# the A/B pair for the lost-motion test: same part, same work zero, B 40 mm (1600 X steps)
# to the right of A, in the free area of Jamie's 141.5 x 125 box (clear of the coupons below
# Y 45 and the logo at X 14-46, Y 55-85). The extra 0.01 mm keeps every path point off a
# half step (tool radius 1.5875 and bore orbit radii are whole + half steps): on a tie the
# 3-decimal G-code rounds A and B differently and their snapped paths would differ by a step.
PAIR_ORIGINS = {"A": (60.01, 60.01), "B": (100.01, 60.01)}


def testpart_at(stock: geom.Stock, x0: float, y0: float, name: str, tool: str = "102",
                depth: float = 1.5) -> Job:
    """The test part (TEST_BORES, 26 x 16 pocket, 3 mm boss) laid out compactly with its
    lower-left corner at (x0, y0) on the stock."""
    t = TOOLS[tool]
    job = Job(name, stock, t)
    feats = {}
    for d, bx in zip(TEST_BORES, PART_BORE_X):
        cx, cy = x0 + bx, y0 + PART_BORE_Y
        job.ops.append(ops.bore(f"bore {d:.2f}", cx, cy, d, t, depth))
        feats[f"bore {d:.2f}"] = {"center": [round(cx, 3), round(cy, 3)], "dia": d}
    pw, ph = PART_POCKET
    pk = box(x0, y0, x0 + pw, y0 + ph)
    bx0, by0 = x0 + (pw - PART_BOSS) / 2, y0 + (ph - PART_BOSS) / 2
    boss = box(bx0, by0, bx0 + PART_BOSS, by0 + PART_BOSS)
    job.ops.append(ops.pocket(f"pocket {pw:g}x{ph:g} with boss", pk.difference(boss), t, depth))
    feats["pocket"] = {"lo": [x0, y0], "hi": [round(x0 + pw, 3), round(y0 + ph, 3)]}
    feats["boss"] = {"lo": [round(bx0, 3), round(by0, 3)],
                     "hi": [round(bx0 + PART_BOSS, 3), round(by0 + PART_BOSS, 3)]}
    job.meta = {"origin": [x0, y0], "depth": depth, "features": feats}
    return job


def testpair(stock: geom.Stock, tool: str = "102", depth: float = 1.5) -> list[Job]:
    """Copy A (run WITHOUT lost-motion compensation) and copy B (run WITH it): two jobs,
    same work zero. job.json "comp" tells the runner which; the G-code is the same part."""
    out = []
    for k, (x0, y0) in PAIR_ORIGINS.items():
        comp = k == "B"
        j = testpart_at(stock, x0, y0, f"testpart-{k}-{'comp' if comp else 'nocomp'}", tool, depth)
        j.meta = {**j.meta, "copy": k, "comp": comp,
                  "run": "with lost-motion compensation (comp: true)" if comp
                  else "WITHOUT compensation (comp: false)"}
        out.append(j)
    return out


# A1 B1 B2 A2 (2026-12-19): A and B on opposite diagonals so tool wear over time AND a slope
# in the plate both cancel in (B1+B2)-(A1+A2); A2-A1 measures wear/order directly. Shifts of
# 40 mm = 1600 whole steps, so every copy is the same snapped path. Clear of 2026-12-18 cuts
# (coupons X6-50 Y6-37, logo mark X14-46 Y55-85) in Jamie's 141.5 x 169.9 box.
ABBA_ORIGINS = {"A1": (60.01, 60.01), "B1": (100.01, 60.01),
                "B2": (60.01, 100.01), "A2": (100.01, 100.01)}
WITNESS = {"start": {"X": ((60.01, 140.01), (75.01, 140.01)), "Y": ((85.01, 135.01), (85.01, 150.01))},
           "end": {"X": ((60.01, 156.01), (75.01, 156.01)), "Y": ((95.01, 135.01), (95.01, 150.01))}}


def witness(stock: geom.Stock, when: str, tool: str = "102", depth: float = 1.5) -> Job:
    """Two straight slots (one along X, one along Y): their widths are the tool's cutting
    diameter at that moment (wear, runout, BUE). Cut before and after the test parts."""
    t = TOOLS[tool]
    job = Job(f"witness-{when}", stock, t)
    feats = {}
    for ax, (a, b) in WITNESS[when].items():
        job.ops.append(ops.slot(f"witness {ax} slot", a, b, t, depth))
        feats[f"slot {ax}"] = {"from": list(a), "to": list(b), "width_nominal": t.dia}
    job.meta = {"origin": list(WITNESS[when]["X"][0]), "depth": depth, "features": feats,
                "comp": False, "run": "WITHOUT compensation (measures the tool)"}
    return job


def abba(stock: geom.Stock, tool: str = "102", depth: float = 1.5) -> list[Job]:
    """witness-start, A1, B1, B2, A2, witness-end: run in this order."""
    out = [witness(stock, "start", tool, depth)]
    for k, (x0, y0) in ABBA_ORIGINS.items():
        comp = k.startswith("B")
        j = testpart_at(stock, x0, y0, f"testpart-{k}-{'comp' if comp else 'nocomp'}", tool, depth)
        j.meta = {**j.meta, "copy": k, "comp": comp,
                  "run": "with lost-motion compensation (comp: true)" if comp
                  else "WITHOUT compensation (comp: false)"}
        out.append(j)
    out.append(witness(stock, "end", tool, depth))
    return out


# Fit test (2026-12-19): pin-gauge go/no-go slots. Each width is cut twice: as a slot long in X
# (its width is a Y size) and long in Y (width is an X size). Widths are the target fit plus the
# inside-wall correction measured on the compensated A/B pockets (cut ~0.20 mm under), so they are
# sized for how this machine actually cuts with the same tool, feeds and depth.
FIT_PIN_MM = 5.08          # the .200" pin
FIT_CLEARANCE_MM = 0.02
FIT_WALL_CORR_MM = 0.20    # B pockets measured 0.21-0.23 under (calipers), bores 0.13-0.18 (pins)
FIT_STEPS_MM = (-0.05, 0.0, 0.05)
FIT_LEN_MM = 12.0
FIT_ORIGINS = {"A": (60.01, 10.01), "B": (100.01, 10.01)}  # 40 mm apart = whole steps


def fit_widths() -> tuple[float, ...]:
    base = FIT_PIN_MM + FIT_CLEARANCE_MM + FIT_WALL_CORR_MM
    return tuple(round(base + d, 3) for d in FIT_STEPS_MM)


def fitpart_at(stock: geom.Stock, x0: float, y0: float, name: str, tool: str = "102",
               depth: float = 1.5) -> Job:
    """Three slots long in Y (X widths) in a row, three long in X (Y widths) stacked above."""
    t = TOOLS[tool]
    job = Job(name, stock, t)
    feats = {}
    for i, w in enumerate(fit_widths()):
        vx = x0 + 9.0 * i
        v = box(vx, y0, vx + w, y0 + FIT_LEN_MM)
        job.ops.append(ops.pocket(f"X-width {w:.2f}", v, t, depth))
        feats[f"X-width {w:.2f}"] = {"lo": [round(vx, 3), y0], "hi": [round(vx + w, 3), round(y0 + FIT_LEN_MM, 3)],
                                     "designed": w, "measures": "X"}
        hy = y0 + 16.0 + 8.0 * i
        h = box(x0, hy, x0 + FIT_LEN_MM, hy + w)
        job.ops.append(ops.pocket(f"Y-width {w:.2f}", h, t, depth))
        feats[f"Y-width {w:.2f}"] = {"lo": [x0, round(hy, 3)], "hi": [round(x0 + FIT_LEN_MM, 3), round(hy + w, 3)],
                                     "designed": w, "measures": "Y"}
    job.meta = {"origin": [x0, y0], "depth": depth, "features": feats,
                "target_pin_mm": FIT_PIN_MM, "wall_correction_mm": FIT_WALL_CORR_MM}
    return job


def fitpair(stock: geom.Stock, tool: str = "102", depth: float = 1.5) -> list[Job]:
    out = []
    for k, (x0, y0) in FIT_ORIGINS.items():
        comp = k == "B"
        j = fitpart_at(stock, x0, y0, f"fit-{k}-{'comp' if comp else 'nocomp'}", tool, depth)
        j.meta = {**j.meta, "copy": k, "comp": comp,
                  "run": "with lost-motion compensation (comp: true)" if comp
                  else "WITHOUT compensation (comp: false)"}
        out.append(j)
    return out


# Test matrix (2026-12-19, Jamie: "not one thesis but several, compete them"). 16 cells of one
# X-width slot + one Y-width slot (designed 5.30, the .200" pin fit), over
#   C  X compensation 0 / 75 / 125 / 175 um   (per run: job.json comp_um)
#   F  feed 50 % / 100 % of the tool's        (per run: in the G-code)
#   S  spring pass none / yes                 (per cell: the pocket cut twice)
# 8 runs (C x F), each with an S=no and an S=yes cell. Cells and run order are shuffled with a
# fixed seed so position on the plate and time (wear) do not line up with any factor.
MX_W = 5.30
MX_L = 8.0
MX_COMP_UM = (0.0, 75.0, 125.0, 175.0)
MX_FEED = (0.5, 1.0)
MX_GRID = {"x0": 60.01, "y0": 10.01, "dx": 18.3, "dy": 10.5, "cols": 4, "rows": 4}  # whole steps
MX_SEED = 20261219


def matrix_plan() -> list[dict]:
    """[{run, order, comp_um, feed, cells: [{spring, slot, lo}]}] in run order."""
    import random
    rng = random.Random(MX_SEED)
    g = MX_GRID
    runs = [(c, f) for c in MX_COMP_UM for f in MX_FEED]
    rng.shuffle(runs)
    while True:  # reshuffle until no factor lines up with a row or column of the plate
        slots = [(c, r) for r in range(g["rows"]) for c in range(g["cols"])]
        rng.shuffle(slots)
        if _balanced(runs, slots, g):
            break
    out = []
    for i, (c, f) in enumerate(runs):
        cells = []
        for spring in (False, True):
            col, row = slots.pop()
            cells.append({"spring": spring, "slot": [col, row],
                          "lo": [round(g["x0"] + col * g["dx"], 3), round(g["y0"] + row * g["dy"], 3)]})
        out.append({"run": f"mx{i + 1}-c{int(c)}-f{int(f * 100)}", "order": i + 1, "comp_um": c,
                    "feed": f, "cells": cells})
    return out


def _balanced(runs, slots, g) -> bool:
    """slots are popped from the end, two per run (plain then spring). Every row and column
    holds 2 spring cells and 2 of each feed; every comp level's 4 cells use 3+ rows and 3+ cols."""
    rest = list(slots)
    cells = []
    for c, f in runs:
        for spring in (False, True):
            col, row = rest.pop()
            cells.append((c, f, spring, col, row))
    for axis in (3, 4):
        for v in range(g["cols"] if axis == 3 else g["rows"]):
            line = [x for x in cells if x[axis] == v]
            if sum(x[2] for x in line) != 2 or sum(x[1] == MX_FEED[0] for x in line) != 2:
                return False
    for c in MX_COMP_UM:
        mine = [x for x in cells if x[0] == c]
        if len({x[3] for x in mine}) < 3 or len({x[4] for x in mine}) < 3:
            return False
    return True


def matrix_job(stock: geom.Stock, run: dict, tool: str = "102", depth: float = 1.5) -> Job:
    base = TOOLS[tool]
    t = replace(base, feed=round(base.feed * run["feed"], 1), plunge=round(base.plunge * run["feed"], 1))
    job = Job(run["run"], stock, t)
    feats = {}
    for cell in run["cells"]:
        x, y = cell["lo"]
        tag = "spring" if cell["spring"] else "plain"
        v = box(x, y, x + MX_W, y + MX_L)
        h = box(x + MX_W + 2.5, y, x + MX_W + 2.5 + MX_L, y + MX_W)
        for kind, g in (("X-width", v), ("Y-width", h)):
            for k in range(2 if cell["spring"] else 1):
                job.ops.append(ops.pocket(f"{kind} {tag}" + (" (spring)" if k else ""), g, t, depth))
            feats[f"{kind} {tag}"] = {"lo": [round(g.bounds[0], 3), round(g.bounds[1], 3)],
                                      "hi": [round(g.bounds[2], 3), round(g.bounds[3], 3)],
                                      "designed": MX_W, "measures": kind[0], "spring": cell["spring"]}
    comp = run["comp_um"] > 0
    job.meta = {"origin": run["cells"][0]["lo"], "depth": depth, "features": feats, "comp": comp,
                "comp_um": {"X": run["comp_um"]} if comp else None, "feed_scale": run["feed"],
                "order": run["order"], "matrix_seed": MX_SEED,
                "run": f"comp X {run['comp_um']:g} um, feed {int(run['feed'] * 100)} %"}
    return job


def build(job: Job, root: Path = JOBS_ROOT, png: bool = True) -> dict:
    out = root / time.strftime("%Y-%m-%d") / job.name
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    for op in job.ops:
        op.moves = gcode.simplify(op.moves)
    rep = dfm.check(job)
    hdr = [f"stock {job.stock.x}x{job.stock.y}x{job.stock.z} mm {job.stock.material}",
           f"tool {job.tool.name}", f"router dial {job.tool.router_dial}",
           "work zero: stock lower-left corner, top face", "generated by cam.jobs; spindle by hand",
           f"DFM {'OK' if rep.ok else 'NOT OK'}; est. {rep.cycle_s / 60:.1f} min"]
    hdr += [f"plate {i + 1}: {n}" for i, n in enumerate(job.meta.get("names", []))]
    text = gcode.write(job.name, job.moves(), hdr)
    (out / "job.nc").write_text(text)
    (out / "dfm.txt").write_text(rep.text() + "\n")
    pv = preview.write(job.stock, [(op.name, op.area, op.moves) for op in job.ops],
                       out / "preview.svg", png=png)
    preview.result_png(rep.heightmap, job.stock,
                       [op.meta.get("part", op.area) for op in job.ops], out / "result.png")
    meta = {"name": job.name, "stock": job.stock.__dict__, "tool": job.tool.key,
            "lines": text.count("\n"), "dfm_ok": rep.ok, "cycle_min": round(rep.cycle_s / 60, 1),
            "dir": str(out), **job.meta}
    (out / "job.json").write_text(json.dumps(meta, indent=2))
    for fn, body in job.docs.items():
        (out / fn).write_text(body)
    return {**meta, "report": rep, "png": str(pv), "check_s": time.time() - t0}


def _slug(s: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in s.lower()).strip("-")


def _dims(s: str, n: int) -> tuple[float, ...]:
    v = tuple(float(a) for a in s.lower().split("x"))
    if len(v) != n or any(a <= 0 for a in v):
        raise argparse.ArgumentTypeError(f"expected {n} positive sizes like 150x40{'x3.175' if n == 3 else ''}")
    return v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="cam.jobs")
    ap.add_argument("kind", choices=["nameplate", "nameplates", "logo", "testpart", "coupon", "testpair", "abba"])
    ap.add_argument("text", nargs="*", default=[], help="nameplate: the name; nameplates: the names "
                    "(default: the team)")
    ap.add_argument("--stock", required=True, help="XxYxZ mm (for nameplates: the sheet)")
    ap.add_argument("--plate", help="nameplates: plate WxH mm")
    ap.add_argument("--gap", type=float, default=None,
                    help="mm between plates (default 3, or 8 with --cutout)")
    ap.add_argument("--margin", type=float, default=None,
                    help="mm from sheet edge to plates (default 3, or 5 with --cutout)")
    ap.add_argument("--cutout", nargs="?", const="102", default=None,
                    help="nameplates: also a profile job with this flat tool (default #102)")
    ap.add_argument("--tabs", type=int, default=4)
    ap.add_argument("--tool", default=None)
    ap.add_argument("--depth", type=float, default=None)
    ap.add_argument("--sub", default="OTTERCNC")
    ap.add_argument("--logo", action="store_true", help="nameplate(s): OtterCNC mark at the left")
    ap.add_argument("--origin", default="5,5",
                    help="coupon: X,Y mm of the coupon's lower-left corner on the stock")
    ap.add_argument("--text_style", choices=["fill", "outline"], default=None,
                    help="coupon: text style (default: outline on #501, fill on #301)")
    ap.add_argument("--no-png", action="store_true")
    a = ap.parse_args(argv)
    st = geom.Stock(*_dims(a.stock, 3))
    kw = {k: v for k, v in (("tool", a.tool), ("depth", a.depth)) if v is not None}
    t0 = time.time()
    if a.kind == "nameplate":
        if len(a.text) != 1:
            ap.error('nameplate takes one name, quoted: "JAMIE MARWELL"')
        jobs = [nameplate(a.text[0], st, sub=a.sub, logo=a.logo, **kw)]
    elif a.kind == "nameplates":
        if not a.plate:
            ap.error("nameplates needs --plate WxH")
        gap = a.gap if a.gap is not None else (8.0 if a.cutout else 3.0)
        margin = a.margin if a.margin is not None else (5.0 if a.cutout else 3.0)
        jobs = nameplates(a.text or TEAM, _dims(a.plate, 2), st, sub=a.sub, gap=gap,
                          margin=margin, cutout=a.cutout, tabs=a.tabs, logo=a.logo, **kw)
    elif a.kind == "coupon":
        if a.depth is not None:
            ap.error("coupon depths are fixed (0.05-0.20 ladder, 0.15 text)")
        try:
            org = tuple(float(v) for v in a.origin.split(","))
        except ValueError:
            org = ()
        if len(org) != 2:
            ap.error("--origin takes X,Y in mm, e.g. 10,10")
        tools = [a.tool] if a.tool else list(COUPON_COLS)
        try:
            jobs = [coupon(st, tool=k, origin=org, text_style=a.text_style) for k in tools]
        except ValueError as e:
            ap.error(str(e))
    elif a.kind == "logo":
        jobs = [logo(st, **kw)]
    elif a.kind == "testpair":
        jobs = testpair(st, **kw)
    elif a.kind == "abba":
        jobs = abba(st, **kw)
    else:
        jobs = [testpart(st, **kw)]
    ok = True
    for job in jobs:
        res = build(job, png=not a.no_png)
        ok &= res["dfm_ok"]
        print(res["report"].text())
        print(f"-> {res['dir']}\n")
    print(f"{len(jobs)} job(s) in {time.time() - t0:.1f} s")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
