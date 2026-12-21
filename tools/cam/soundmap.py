"""Sound map: every kind of move our programs make, in the air, labelled section by section.

Run it twice as a job (router off, then router on): straight moves on each axis over a feed
sweep, diagonals, a shallow angle, plunges, a CAM-style ramp, a bore-style helix, circles,
square corners, pocket zig-zag, tiny reversals and a dense engraving-like stream. The whole
program stays at or above Z +10 of the plate top, so it cannot reach metal in any mode; an air
cut lifts it further. job.json "sections" gives each section's G-code line range for the
analysis (acoustic_report tracks which line was executing).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import cv2
import numpy as np

Z_LOW = 10.0   # mm above the plate: the lowest the program ever goes
Z_HIGH = 15.0
ORIGIN = (60.0, 60.0)  # work XY; the map stays inside ORIGIN + (70, 70)
SIZE = 70.0
FEEDS = (100.0, 250.0, 500.0, 1000.0, 1500.0, 2000.0, 2500.0)  # every XY kind runs at every one
Z_FEEDS = (60.0, 120.0, 250.0, 400.0, 600.0)
TARGET_S = 6.0  # one repetition of a shape lasts about this long
MIN_SECTION_S = 5.0


class Prog:
    def __init__(self) -> None:
        self.lines: list[str] = ["(sound map: air only, never below Z +10)", "G21 G90 G17 G94"]
        self.sections: list[dict] = []
        self.x, self.y, self.z = ORIGIN[0] + SIZE / 2, ORIGIN[1] + SIZE / 2, Z_HIGH
        self.lines.append(f"G1 X{self.x:.3f} Y{self.y:.3f} Z{Z_HIGH:.3f} F1500")  # the runner's lead-in lifts first

    def go(self, x=None, y=None, z=None, f=1000.0) -> None:
        x = self.x if x is None else x
        y = self.y if y is None else y
        z = self.z if z is None else z
        if not (ORIGIN[0] - 1e-9 <= x <= ORIGIN[0] + SIZE + 1e-9 and ORIGIN[1] - 1e-9 <= y <= ORIGIN[1] + SIZE + 1e-9):
            raise ValueError(f"sound map left its square: {x:.3f}, {y:.3f}")
        if z < Z_LOW - 1e-9:
            raise ValueError(f"sound map below Z +{Z_LOW}: {z}")
        self.lines.append(f"G1 X{x:.3f} Y{y:.3f} Z{z:.3f} F{f:g}")
        self.x, self.y, self.z = x, y, z

    def section(self, name: str, kind: str, feed: float | None, body) -> None:
        self.go(z=Z_HIGH, f=600.0)
        self.go(ORIGIN[0] + SIZE / 2, ORIGIN[1] + SIZE / 2, f=1500.0)  # every section starts at the centre
        first = len(self.lines) + 1
        self.lines.append(f"({name})")
        body()
        self.sections.append({"name": name, "kind": kind, "feed": feed, "first_line": first,
                              "last_line": len(self.lines)})


def _reps(path_mm: float, feed: float) -> int:
    return max(1, math.ceil(MIN_SECTION_S / (path_mm / feed * 60.0)))


def _size(per_mm: float, fixed_mm: float, feed: float, lo: float, hi: float) -> float:
    """The characteristic size L that makes one repetition (path = per_mm * L + fixed_mm) last
    about TARGET_S at this feed, kept between lo and hi."""
    want = feed / 60.0 * TARGET_S
    return max(lo, min(hi, (want - fixed_mm) / per_mm))


def build() -> Prog:
    p = Prog()
    cx, cy = ORIGIN[0] + SIZE / 2, ORIGIN[1] + SIZE / 2
    r2 = math.sqrt(2.0)

    def there_and_back(dx, dy, dz, f):
        p.go(cx + dx, cy + dy, Z_HIGH + dz, f=f)
        p.go(cx, cy, Z_HIGH, f=f)

    kinds = []

    def kind(name, k, per_mm, fixed, lo, hi):
        def deco(fn):
            kinds.append((name, k, per_mm, fixed, lo, hi, fn))
            return fn
        return deco

    @kind("line X", "line", 2.0, 0.0, 3.0, 30.0)
    def _(L, f):
        there_and_back(L, 0, 0, f)

    @kind("line Y", "line", 2.0, 0.0, 3.0, 30.0)
    def _(L, f):
        there_and_back(0, L, 0, f)

    @kind("diagonal 45", "diagonal", 2.0 * r2, 0.0, 3.0, 25.0)
    def _(L, f):
        there_and_back(L, L, 0, f)

    @kind("angle 15", "diagonal", 2.0 / math.cos(math.radians(15)), 0.0, 3.0, 30.0)
    def _(L, f):
        there_and_back(L, L * math.tan(math.radians(15)), 0, f)

    @kind("ramp 3deg", "ramp", 2.0 / math.cos(math.radians(3)), 0.0, 3.0, 30.0)
    def _(L, f):
        there_and_back(L, 0, -L * math.tan(math.radians(3)), f)

    @kind("square corners", "corners", 4.0, 0.0, 2.0, 30.0)
    def _(L, f):
        x0, y0 = cx - L / 2, cy - L / 2
        p.go(x0, y0, f=f)
        for x, y in ((x0 + L, y0), (x0 + L, y0 + L), (x0, y0 + L), (x0, y0)):
            p.go(x, y, f=f)

    @kind("circle", "circle", 2.0 * math.pi, 0.0, 2.0, 25.0)
    def _(L, f):
        seg = max(2.0, min(10.0, 360.0 / (2 * math.pi * L / 0.5)))  # ~0.5 mm chords
        p.go(cx + L, cy, f=f)
        for i in range(1, int(round(360 / seg)) + 1):
            a = math.radians(i * 360.0 / round(360 / seg))
            p.go(cx + L * math.cos(a), cy + L * math.sin(a), f=f)

    @kind("helix r2.5", "helix", 2.0 * math.pi * 2.5, 0.0, 1.0, 5.0)
    def _(turns, f):  # L = turns, 1 mm down per turn, then straight back up
        n = max(1, int(round(turns)))
        p.go(cx + 2.5, cy, Z_HIGH, f=f)
        steps = 72 * n
        for i in range(1, steps + 1):
            a = math.radians(i * 5.0)
            p.go(cx + 2.5 * math.cos(a), cy + 2.5 * math.sin(a), Z_HIGH - i / 72.0, f=f)
        p.go(z=Z_HIGH, f=min(f, 600.0))

    @kind("zigzag pocket", "zigzag", 12.0, 13.2, 2.0, 20.0)
    def _(L, f):  # 12 passes of length L, 1.1 mm stepover
        x0, y0 = cx - L / 2, cy - 7.0
        p.go(x0, y0, f=f)
        for i in range(12):
            p.go(x=x0 + (L if i % 2 == 0 else 0.0), f=f)
            p.go(y=y0 + (i + 1) * 1.1, f=f)

    @kind("reversals 0.5 X", "reversals", 1.0, 0.0, 1.0, 1.0)
    def _(L, f):
        p.go(x=cx + 0.5, f=f), p.go(x=cx, f=f)

    @kind("reversals 0.5 Y", "reversals", 1.0, 0.0, 1.0, 1.0)
    def _(L, f):
        p.go(y=cy + 0.5, f=f), p.go(y=cy, f=f)

    @kind("dense stream 0.2mm", "stream", 1.0, 0.0, 4.0, 40.0)
    def _(L, f):  # engraving-like: 0.2 mm segments along a wave, length L
        x0 = cx - L / 2
        p.go(x0, cy, f=f)
        for i in range(1, int(L / 0.2) + 1):
            x = x0 + i * 0.2
            p.go(x, cy + 2.0 * math.sin(x * 0.8), f=f)

    for name, k, per_mm, fixed, lo, hi, fn in kinds:
        for f in FEEDS:
            L = _size(per_mm, fixed, f, lo, hi)
            reps = _reps(per_mm * L + fixed, f)
            p.section(f"{name} F{f:g}", k, f, lambda fn=fn, L=L, f=f, reps=reps: [fn(L, f) for _ in range(reps)])

    for f in Z_FEEDS:
        def plunge(f=f):
            for _ in range(_reps(2 * (Z_HIGH - Z_LOW), f)):
                p.go(z=Z_LOW, f=f), p.go(z=Z_HIGH, f=f)
        p.section(f"plunge Z F{f:g}", "plunge", f, plunge)

    p.go(z=Z_HIGH, f=600.0)
    p.lines.append("M2")
    return p


def preview(p: Prog, path: Path) -> None:
    s = 8
    img = np.full((int(SIZE * s) + 40, int(SIZE * s) + 40, 3), 255, np.uint8)
    pts = []
    for ln in p.lines:
        if ln.startswith("G1 X"):
            w = dict((t[0], float(t[1:])) for t in ln.split()[1:] if t[0] in "XY")
            pts.append((int((w["X"] - ORIGIN[0]) * s) + 20, int((ORIGIN[1] + SIZE - w["Y"]) * s) + 20))
    for a, b in zip(pts, pts[1:]):
        cv2.line(img, a, b, (180, 90, 30), 1, cv2.LINE_AA)
    cv2.putText(img, "sound map (air only, Z >= +10)", (20, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1)
    cv2.imwrite(str(path), img)


def write(out: Path) -> dict:
    p = build()
    out.mkdir(parents=True, exist_ok=True)
    (out / "job.nc").write_text("\n".join(p.lines) + "\n")
    (out / "dfm.txt").write_text("DFM: soundmap: OK (air only: every point at or above Z +10 of the plate)\n")
    preview(p, out / "preview.svg.png")
    meta = {"name": f"{out.parent.name}/{out.name}", "dfm_ok": True, "comp": False,
            "tool": "102", "stock": {"x": 141.5, "y": 169.9, "z": 3.15, "material": "6061"},
            "sections": p.sections, "z_min_mm": Z_LOW,
            "run": "air cut twice: router OFF, then router ON at dial 1 (never in metal)"}
    (out / "job.json").write_text(json.dumps(meta, indent=2))
    return meta
