"""Surface height map: probe a grid, then bend the job's Z to follow the surface.

Why: our plate sat 0.3-0.6 mm off flat across a job (2026-12-19), so a 0.2 mm engraving was
air at one corner and 0.8 mm deep at the other. bCNC ("Autolevel", since ~2015), CNCjs (#32,
#959 widget, #990 bilinear) and gSender (#74, #798, #923) all add the same feature. This is our
own implementation of the behaviour, written against the failures their users reported:

- bCNC #603: the first move was interpolated from X0 Y0 Z0 (a start point nobody commanded).
  Here the first segment has no start; only its end point is corrected.
- bCNC #954 / 6cf1728: outside the probed area the edge slope was extrapolated without limit.
  Here the position is clamped to the grid, so outside it the nearest edge height is used.
- bCNC #953 / 637f8a2: a move with no XY travel (a pure plunge, a repeated point) kept its raw Z.
  Here every end point is corrected, whatever moved.
- bCNC #551, #1475 / d745aec: relative (G91) jobs were split as if absolute. Here correction runs
  on cam.gcode.Seg, which are absolute work coordinates after parsing, so G91 cannot leak in.
- bCNC #1076, #1812 / 7894fb7: G53 moves were rewritten as work moves. Our parser refuses G53 in a
  job, and the runner adds G53 itself, after correction.
- bCNC #599, #1233: negative grid ranges and the X=0 column. The grid here is any rectangle in
  machine coordinates; index arithmetic does not care about sign.
- CNCjs #1070 / 23a19a3b: a grid probed in inches stored as mm. Maps are mm only; a probe report
  is accepted only with its unit declared mm.
- CNCjs 78b68238: measurements stored at the touched XY, not the grid node. Here a report must
  land within `xy_tol_mm` of its node and is stored at the node.
- bCNC #1813: a probe that found nothing left the scan hung. A report with the fail flag (":0")
  refuses the whole map instead of recording a point.
- bCNC #1206, #956: retracting to full safe Z between points made scans slow. The probe plan
  retracts only `hop_mm` above the highest height measured so far, then to full clearance at
  the end.

The map is stored in MACHINE coordinates (it describes the plate on the table), so moving work
zero in XY does not invalidate it. The correction applied is relative to the height at the point
where work Z zero was taken (`ref_mxy`): zero correction there, by construction.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from cam.gcode import Seg

MAX_NODES = 400  # a 20 x 20 grid; bigger is a mistake in the spacing, not a wish
MAX_RANGE_MM = 3.0  # a map whose heights span more than this is a bad probe, not a warped plate
DEFAULT_SEG_MM = 2.0  # longest piece a corrected move is split into
PRB = re.compile(r"^\[PRB:(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)(?:,[-\d.,]*)?:([01])\]$")


class HeightMapError(ValueError):
    pass


@dataclass(frozen=True)
class Grid:
    """Probe nodes over a rectangle in machine coordinates (mm). nx, ny >= 2."""
    x0: float
    y0: float
    x1: float
    y1: float
    nx: int
    ny: int

    def __post_init__(self) -> None:
        vals = (self.x0, self.y0, self.x1, self.y1)
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in vals):
            raise HeightMapError("grid corners must be finite numbers")
        if self.nx < 2 or self.ny < 2:
            raise HeightMapError("a grid needs at least 2 x 2 nodes")
        if self.nx * self.ny > MAX_NODES:
            raise HeightMapError(f"{self.nx * self.ny} nodes is over the {MAX_NODES} limit")
        if self.x1 <= self.x0 or self.y1 <= self.y0:
            raise HeightMapError("grid needs x0 < x1 and y0 < y1")

    def node(self, i: int, j: int) -> tuple[float, float]:
        return (self.x0 + (self.x1 - self.x0) * i / (self.nx - 1),
                self.y0 + (self.y1 - self.y0) * j / (self.ny - 1))

    def order(self) -> list[tuple[int, int]]:
        """Serpentine: row by row, alternating direction, so no row ends with a long travel."""
        out = []
        for j in range(self.ny):
            cols = range(self.nx) if j % 2 == 0 else range(self.nx - 1, -1, -1)
            out.extend((i, j) for i in cols)
        return out


def plan_grid(x0: float, y0: float, x1: float, y1: float, spacing_mm: float) -> Grid:
    """A grid covering the rectangle with nodes at most `spacing_mm` apart (corners included)."""
    if not spacing_mm > 0:
        raise HeightMapError("spacing must be > 0")
    lo_x, hi_x = sorted((x0, x1))
    lo_y, hi_y = sorted((y0, y1))
    nx = max(2, math.ceil((hi_x - lo_x) / spacing_mm - 1e-9) + 1)
    ny = max(2, math.ceil((hi_y - lo_y) / spacing_mm - 1e-9) + 1)
    return Grid(lo_x, lo_y, hi_x, hi_y, nx, ny)


def probe_plan(grid: Grid, clear_z: float, depth_mm: float, seek_feed: float = 150.0,
               travel_feed: float = 1000.0, hop_mm: float = 2.0) -> list[dict]:
    """The scan as steps, for an executor that has a probe grant (our policy refuses G38 today).

    Each node: travel at the current hop height, then probe down by at most `depth_mm` with
    G38.3 (no alarm on a miss: the executor must check the report's flag and stop the scan).
    Heights are unknown before the first touch, so the first hop is `clear_z` (machine Z)."""
    if depth_mm <= 0 or hop_mm <= 0 or seek_feed <= 0 or travel_feed <= 0:
        raise HeightMapError("depth, hop and feeds must be > 0")
    steps: list[dict] = [{"kind": "move", "z": clear_z, "feed": travel_feed}]
    for i, j in grid.order():
        x, y = grid.node(i, j)
        steps.append({"kind": "move", "x": x, "y": y, "feed": travel_feed})
        steps.append({"kind": "probe", "node": (i, j), "line": f"G91 G21 G38.3 Z{-depth_mm:.3f} F{seek_feed:g}"})
        steps.append({"kind": "hop", "above_highest_mm": hop_mm, "feed": travel_feed})
    steps.append({"kind": "move", "z": clear_z, "feed": travel_feed})
    return steps


@dataclass(frozen=True)
class HeightMap:
    grid: Grid
    z: tuple[tuple[float, ...], ...]  # z[j][i]: machine Z of the surface at node (i, j)
    source: str = ""

    def __post_init__(self) -> None:
        if len(self.z) != self.grid.ny or any(len(r) != self.grid.nx for r in self.z):
            raise HeightMapError("height table does not match the grid")
        flat = [v for r in self.z for v in r]
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in flat):
            raise HeightMapError("height table has a missing or non-finite value")
        if max(flat) - min(flat) > MAX_RANGE_MM:
            raise HeightMapError(f"heights span {max(flat) - min(flat):.3f} mm, over {MAX_RANGE_MM} mm: "
                                 "re-probe (a missed touch or a lifted plate)")

    def height(self, x: float, y: float) -> float:
        """Bilinear between the four nodes around (x, y); clamped to the grid at its edges."""
        g = self.grid
        u = (min(max(x, g.x0), g.x1) - g.x0) / (g.x1 - g.x0) * (g.nx - 1)
        v = (min(max(y, g.y0), g.y1) - g.y0) / (g.y1 - g.y0) * (g.ny - 1)
        i, j = min(int(u), g.nx - 2), min(int(v), g.ny - 2)
        fu, fv = u - i, v - j
        z = self.z
        return ((1 - fu) * (1 - fv) * z[j][i] + fu * (1 - fv) * z[j][i + 1]
                + (1 - fu) * fv * z[j + 1][i] + fu * fv * z[j + 1][i + 1])

    def inside(self, x: float, y: float, tol: float = 1e-6) -> bool:
        g = self.grid
        return g.x0 - tol <= x <= g.x1 + tol and g.y0 - tol <= y <= g.y1 + tol

    def plane(self) -> dict:
        """Least-squares plane z = a + b x + c y through the nodes, and what is left over:
        tilt is what a re-zero or shim fixes, the residual is what only a map fixes."""
        pts = [(*self.grid.node(i, j), self.z[j][i]) for j in range(self.grid.ny) for i in range(self.grid.nx)]
        n = len(pts)
        mx, my, mz = (sum(p[k] for p in pts) / n for k in range(3))
        sxx = sum((p[0] - mx) ** 2 for p in pts)
        syy = sum((p[1] - my) ** 2 for p in pts)
        sxy = sum((p[0] - mx) * (p[1] - my) for p in pts)
        sxz = sum((p[0] - mx) * (p[2] - mz) for p in pts)
        syz = sum((p[1] - my) * (p[2] - mz) for p in pts)
        det = sxx * syy - sxy * sxy
        b = (sxz * syy - syz * sxy) / det if det else 0.0
        c = (syz * sxx - sxz * sxy) / det if det else 0.0
        a = mz - b * mx - c * my
        res = [p[2] - (a + b * p[0] + c * p[1]) for p in pts]
        zs = [p[2] for p in pts]
        return {"a": a, "b_mm_per_mm": b, "c_mm_per_mm": c,
                "tilt_mm_per_m": 1000.0 * math.hypot(b, c),
                "range_mm": max(zs) - min(zs), "residual_range_mm": max(res) - min(res),
                "residual_rms_mm": math.sqrt(sum(r * r for r in res) / n)}

    def to_json(self) -> str:
        g = self.grid
        return json.dumps({"units": "mm", "frame": "machine",
                           "grid": {"x0": g.x0, "y0": g.y0, "x1": g.x1, "y1": g.y1, "nx": g.nx, "ny": g.ny},
                           "z": [list(r) for r in self.z], "source": self.source}, indent=1)

    @staticmethod
    def from_json(text: str) -> "HeightMap":
        try:
            d = json.loads(text)
            if d.get("units") != "mm" or d.get("frame") != "machine":
                raise HeightMapError("height map must be in mm, machine coordinates")
            g = d["grid"]
            grid = Grid(float(g["x0"]), float(g["y0"]), float(g["x1"]), float(g["y1"]), int(g["nx"]), int(g["ny"]))
            z = tuple(tuple(float(v) for v in row) for row in d["z"])
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, HeightMapError):
                raise
            raise HeightMapError(f"unreadable height map: {exc}") from exc
        return HeightMap(grid, z, str(d.get("source", "")))

    def save(self, path: Path) -> None:
        Path(path).write_text(self.to_json())

    @staticmethod
    def load(path: Path) -> "HeightMap":
        return HeightMap.from_json(Path(path).read_text())


def from_reports(grid: Grid, reports: list[str], units: str = "mm", xy_tol_mm: float = 0.05,
                 source: str = "probe") -> HeightMap:
    """Grbl probe reports ("[PRB:x,y,z:1]", machine coordinates), one per node in grid.order()."""
    if units != "mm":
        raise HeightMapError(f"probe reports in {units!r}: maps are mm only (CNCjs #1070)")
    order = grid.order()
    if len(reports) != len(order):
        raise HeightMapError(f"{len(reports)} probe reports for {len(order)} nodes")
    z = [[math.nan] * grid.nx for _ in range(grid.ny)]
    for (i, j), rep in zip(order, reports):
        m = PRB.match(rep.strip())
        if not m:
            raise HeightMapError(f"not a probe report: {rep!r}")
        if m.group(4) != "1":
            raise HeightMapError(f"node {i},{j}: the probe found no surface (report {rep.strip()!r})")
        x, y, zz = float(m.group(1)), float(m.group(2)), float(m.group(3))
        nx_, ny_ = grid.node(i, j)
        if abs(x - nx_) > xy_tol_mm or abs(y - ny_) > xy_tol_mm:
            raise HeightMapError(f"node {i},{j}: touched at {x:.3f},{y:.3f}, node is {nx_:.3f},{ny_:.3f}")
        z[j][i] = zz
    return HeightMap(grid, tuple(tuple(r) for r in z), source)


def from_function(grid: Grid, f, source: str = "function") -> HeightMap:
    """A map from z = f(x, y) at every node (tests, the simulator, a fitted plane)."""
    return HeightMap(grid, tuple(tuple(float(f(*grid.node(i, j))) for i in range(grid.nx))
                                 for j in range(grid.ny)), source)


@dataclass(frozen=True)
class Applied:
    segs: tuple[Seg, ...]
    max_dz: float
    min_dz: float
    outside: int  # corrected points outside the probed area (edge height used)
    added: int  # pieces added by splitting


def apply(segs: list[Seg], hmap: HeightMap, zero: dict, ref_mxy: tuple[float, float] | None = None,
          max_seg_mm: float = DEFAULT_SEG_MM, max_outside_mm: float = 5.0) -> Applied:
    """Work-coordinate segments -> new segments whose Z follows the surface.

    dz(x, y) = height(machine x, y) - height(ref): zero where work Z zero was taken
    (`ref_mxy`, machine XY; default the work XY origin). Every segment longer than
    `max_seg_mm` in XY is split so the correction follows the surface along it. A point more
    than `max_outside_mm` outside the map refuses the whole job: the plate there is unknown."""
    if not max_seg_mm > 0:
        raise HeightMapError("max_seg_mm must be > 0")
    if any(zero.get(a) is None for a in "XYZ"):
        raise HeightMapError("work zero not set")
    zx, zy = zero["X"], zero["Y"]
    rx, ry = ref_mxy if ref_mxy is not None else (zx, zy)
    if not hmap.inside(rx, ry, tol=max_outside_mm):
        raise HeightMapError(f"work Z zero at machine {rx:.2f},{ry:.2f} is outside the map")
    h_ref = hmap.height(rx, ry)
    out: list[Seg] = []
    dzs: list[float] = []
    outside = added = 0
    prev: Seg | None = None

    def corrected(x: float, y: float, z: float, f: float, line: int, rapid: bool) -> Seg:
        nonlocal outside
        mx, my = x + zx, y + zy
        if not hmap.inside(mx, my, tol=max_outside_mm):
            raise HeightMapError(f"line {line}: X{x:.3f} Y{y:.3f} is more than {max_outside_mm:g} mm "
                                 "outside the height map: probe a larger area")
        if not hmap.inside(mx, my):
            outside += 1
        d = hmap.height(mx, my) - h_ref
        dzs.append(d)
        return Seg(x, y, z + d, f, line, rapid)

    for s in segs:
        if prev is None:
            out.append(corrected(s.x, s.y, s.z, s.f, s.line, s.rapid))
        else:
            L = math.hypot(s.x - prev.x, s.y - prev.y)
            k = max(1, math.ceil(L / max_seg_mm - 1e-9))
            for t in range(1, k + 1):
                f = t / k
                out.append(corrected(prev.x + (s.x - prev.x) * f, prev.y + (s.y - prev.y) * f,
                                     prev.z + (s.z - prev.z) * f, s.f, s.line, s.rapid))
            added += k - 1
        prev = s
    return Applied(tuple(out), max(dzs, default=0.0), min(dzs, default=0.0), outside, added)
