"""Emitted job folders (intent.emit: job.nc + job.json + explain.json, one per tool) -> a Program
for any post, plus the cut map passive learning uses.

job.nc is the router subset (G1 only, rapids as G1 at the rapid feed). Here a G1 at a rapid feed
becomes a real G0 when it starts and ends above the top face (Z > 0), or when it is a straight
retract: the tool going up its own axis (X and Y unchanged) out of the cut, which is how every
pass ends. A move into the material, or sideways inside it, never turns into a rapid. A plunge straight down from a rapid position followed at once
by a straight retract at a rapid feed to the same height is a G81 with G99 (back to R), and
becomes one (the cycle rapids out of the hole where the router program fed out at its rapid
feed); nothing else is recognised as a cycle.

Tool numbers: the plan's tool keys map to the control's tool numbers, either as given, or by
diameter from the tool table read from the control (exactly one tool within 0.02 mm). Anything
ambiguous is refused with the choice to make.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from cam import gcode
from cam.posts.base import Arc, Drill, Move, PostError, Program, Speed, ToolBlock
from cam.tools import RAPID_XY, RAPID_Z, SAFE_Z, TOOLS

DIA_MATCH_MM = 0.02
# a feature kind as a machinist names the cut (the tool comment on each tool change)
CUT_WORD = {"bore": "HOLE", "hole": "HOLE", "pocket": "POCKET", "profile": "PROFILE", "slot": "SLOT",
            "face": "FACE", "text": "ENGRAVING", "chamfer": "CHAMFER"}
_RAPIDS = (RAPID_XY, RAPID_Z)
CLEAR_Z = SAFE_Z  # the clearance plane over the top face (3 mm, the router plan's own travel height)


@dataclass(frozen=True)
class JobPart:
    dir: Path
    tool_key: str
    diameter_mm: float
    tool_name: str
    material: str
    segs: tuple  # gcode.Seg
    explain: tuple  # explain.json segments, or () when they do not line up 1:1 with segs
    name: str = ""  # the plan's job name (job.json)
    machine: str = ""  # the machine the plan was made for (job.json / explain.json)
    cuts: tuple = ()  # (feature kind, depth mm) per feature this tool cuts, in cutting order
    stock: tuple = ()  # (x, y, z mm, material) of the blank the plan cut from
    kind: str = ""  # the tool's kind as planned (drill, spot, flat ...)
    cycles: tuple = ()  # drilling: explain.json "cycles" (one per hole), each segment's "cycle" indexes it

    def does(self) -> str:
        """What this tool cuts, in a machinist's words: "4 HOLES, POCKET 0.236 DEEP" style, kinds
        in cutting order with a count, deepest depth in mm (the post converts nothing here)."""
        order: list = []
        n: dict = {}
        for kind, _ in self.cuts:
            if kind not in n:
                order.append(kind)
            n[kind] = n.get(kind, 0) + 1
        out = []
        for k in order:
            w = CUT_WORD.get(k, k)
            out.append(f"{n[k]} {w}S" if n[k] > 1 else w)
        verb = {"spot": "SPOT DRILL ", "drill": "DRILL "}.get(self.kind, "")
        return verb + ", ".join(out)

    def tags(self) -> tuple | None:
        """The hole cycle each segment belongs to (None for the rest), or None when they do not line up."""
        if not self.explain or not self.cycles:
            return None
        return tuple(e.get("cycle") for e in self.explain)

    def rpms(self) -> tuple | None:
        """The plan's spindle speed per segment, or None when explain.json does not line up."""
        if not self.explain:
            return None
        return tuple(float(e["rpm"]) if e.get("rpm") else None for e in self.explain)


def read_job(d: Path) -> JobPart:
    d = Path(d)
    try:
        meta = json.loads((d / "job.json").read_text())
        text = (d / "job.nc").read_text()
    except (OSError, ValueError) as exc:
        raise PostError(f"cannot read the job in {d.name}: {exc}") from exc
    segs = tuple(s for s in gcode.parse(text, rapid_feed=RAPID_XY) if not s.machine)
    if not segs:
        raise PostError(f"{d.name}: the program has no moves")
    key = str(meta.get("tool") or "")
    tool = TOOLS.get(key)
    ex: list = []
    exdoc: dict = {}
    try:
        exdoc = json.loads((d / "explain.json").read_text())
        ex = exdoc.get("segments") or []
    except (OSError, ValueError):
        ex = []
    dia = float(meta.get("tool_dia_mm") or 0.0) or (tool.dia if tool else 0.0)  # as planned, else the catalog's
    kinds = {str(f.get("id")): (str(f.get("kind") or ""), float(f.get("depth") or 0.0))
             for f in ((meta.get("intent") or {}).get("features") or []) if isinstance(f, dict)}
    order = list(dict.fromkeys(str(e.get("feature")) for e in ex if e.get("feature")))
    order = order or list((exdoc.get("features") or {}).keys())
    st = meta.get("stock") or {}
    stock = (float(st["x"]), float(st["y"]), float(st["z"]), str(st.get("material") or "")) if all(
        isinstance(st.get(k), (int, float)) for k in "xyz") else ()
    return JobPart(d, key, dia, str(meta.get("tool_name") or (tool.name if tool else key)), str(st.get("material") or ""),
                   segs, tuple(ex) if len(ex) == len(segs) else (), str(meta.get("name") or ""),
                   str(meta.get("machine") or exdoc.get("machine") or ""),
                   tuple(kinds[f] for f in order if f in kinds), stock, str(meta.get("tool_kind") or (tool.kind if tool else "")),
                   tuple(exdoc.get("cycles") or ()))


def is_rapid(prev_z: float | None, s, prev_xy: tuple | None = None) -> bool:
    """A router move at a rapid feed that may run as G00 as it stands: straight up out of the cut,
    or wholly at or above the clearance plane. Anything else is split or fed (ops_from_segs)."""
    if s.f not in _RAPIDS or prev_z is None:
        return False
    if prev_z >= CLEAR_Z - 1e-9 and s.z >= CLEAR_Z - 1e-9:
        return True
    return _straight_up(prev_xy, prev_z, s)


def _straight_up(prev_xy: tuple | None, prev_z: float, s) -> bool:
    """A retract: only Z changes, and it goes up. Up the tool's own axis is clear of the cut."""
    return (prev_xy is not None and s.z > prev_z and math.isclose(s.x, prev_xy[0], abs_tol=1e-6)
            and math.isclose(s.y, prev_xy[1], abs_tol=1e-6))


def _moves_for(z: float, xy: tuple | None, s) -> list[Move]:
    """One router segment as a mill runs it. A G1 at the router's rapid feed is the router's way of
    saying "travel"; on a mill that is a G00 only where it is safe:
      - straight up out of the cut;
      - at or above the clearance plane (CLEAR_Z, the top face + 3 mm), sideways or down to it;
      - going up and sideways: straight up first (G00), then across (G00 at the clearance plane,
        else fed at the router's travel feed);
    and fed (G01 at that feed) below the clearance plane: an approach to 0.2 mm over a sawn blank
    or a link inside a pocket is never a rapid. Feed moves stay feed moves."""
    if s.f not in _RAPIDS:
        return [Move(s.x, s.y, s.z, s.f)]
    if xy is None:  # the first move: the post starts the tool at its clearance height above it
        z = math.inf
        xy = (s.x, s.y)
        if s.z >= CLEAR_Z - 1e-9:
            return [Move(s.x, s.y, s.z, s.f, rapid=True)]
        return [Move(s.x, s.y, CLEAR_Z, s.f, rapid=True), Move(s.x, s.y, s.z, s.f)]
    same_xy = math.isclose(s.x, xy[0], abs_tol=1e-6) and math.isclose(s.y, xy[1], abs_tol=1e-6)
    up = s.z > z + 1e-9
    if same_xy and up:
        return [Move(s.x, s.y, s.z, s.f, rapid=True)]
    if up:  # out of the cut and across: up its own axis first
        across = s.z >= CLEAR_Z - 1e-9
        return [Move(xy[0], xy[1], s.z, s.f, rapid=True), Move(s.x, s.y, s.z, s.f, rapid=across)]
    if z >= CLEAR_Z - 1e-9 and s.z >= CLEAR_Z - 1e-9:
        return [Move(s.x, s.y, s.z, s.f, rapid=True)]
    if z >= CLEAR_Z - 1e-9:  # from above the plane to below it: across and down to the plane, then fed
        out = [] if same_xy else [Move(s.x, s.y, z, s.f, rapid=True)]
        if z > CLEAR_Z + 1e-9:
            out.append(Move(s.x, s.y, CLEAR_Z, s.f, rapid=True))
        return out + [Move(s.x, s.y, s.z, s.f)]
    return [Move(s.x, s.y, s.z, s.f)]


def ops_from_segs(segs, rpms=None, tags=None, cycles=()) -> tuple:
    """Moves with real rapids (see _moves_for), G81 cycles where the pattern is exact, arcs where
    the path is circular (fit_arcs), and a Speed where the plan's spindle speed changes.
    rpms: the plan's speed per segment (explain.json), or None.
    tags / cycles: a drilled hole's segments name its canned cycle (intent.drilling): the cycle is
    written in their place, consecutive holes with the same cycle, depth, R, Q and feed as one."""
    moves: list = []
    z, xy, cur = math.inf, None, None
    last = None
    for k, s in enumerate(segs):
        r = rpms[k] if rpms is not None else None
        if r and cur is not None and abs(r - cur) > 0.5:
            moves.append(Speed(float(r)))
        if r:
            cur = r
        t = tags[k] if tags is not None else None
        if t is not None and 0 <= int(t) < len(cycles):
            if t != last:
                moves.append(_cycle_drill(cycles[int(t)]))
                last = t
            z, xy = s.z, (s.x, s.y)
            continue
        last = None
        moves += _moves_for(z, xy, s)
        z, xy = s.z, (s.x, s.y)
    out: list = []
    i = 0
    while i < len(moves):
        if isinstance(moves[i], Drill):  # a planned hole: one cycle, holes alike joined into one block
            d, prev = moves[i], out[-1] if out else None
            if isinstance(prev, Drill) and (prev.cycle, prev.z, prev.r, prev.feed, prev.peck, prev.retract) == \
                    (d.cycle, d.z, d.r, d.feed, d.peck, d.retract):
                out[-1] = Drill(d.cycle, prev.points + d.points, d.z, d.r, d.feed, d.peck, d.retract)
            else:
                out.append(d)
            i += 1
            continue
        d = _drill_at(moves, i)
        if d is None:
            out.append(moves[i])
            i += 1
            continue
        prev = out[-1] if out else None
        if isinstance(prev, Drill) and (prev.z, prev.r, prev.feed) == (d.z, d.r, d.feed):
            out[-1] = Drill("G81", prev.points + d.points, d.z, d.r, d.feed, retract="r")
        else:
            out.append(d)
        i += 3
    return tuple(fit_arcs(out))


# ---------------------------------------------------------------- arcs
ARC_TOL_MM = 0.002      # every point of the run within this of the arc
ARC_FEED_SPREAD = 0.10  # feeds within 10 % of each other share one arc (at the slowest)
ARC_SAG_MM = 0.01       # the arc may stand off a chord's middle by at most this: the plan's polyline was
                        # this circle cut into chords, so the arc is the shape meant (inside dfm's 0.02 mm
                        # gouge band); a coarser polygon is a polygon and stays straight
ARC_MIN_SEGS = 3        # fewer straight moves than this stay straight
ARC_MAX_SWEEP = math.pi  # at most half a turn per G02/G03
ARC_R_MIN, ARC_R_MAX = 0.05, 2000.0


def _circle(p, q, r):
    """Centre of the circle through three XY points, or None when they are (nearly) in line."""
    ax, ay = p
    bx, by = q
    cx, cy = r
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    return ux, uy


def _arc_through(pts):
    """(cx, cy, cw, sweep) when every point (x, y, z) of pts lies on one arc (Z linear in the
    angle: a helix or flat) within ARC_TOL_MM, turning one way, under ARC_MAX_SWEEP; else None."""
    c = _circle(pts[0][:2], pts[len(pts) // 2][:2], pts[-1][:2])
    if c is None:
        return None
    cx, cy = c
    rad = math.hypot(pts[0][0] - cx, pts[0][1] - cy)
    if not ARC_R_MIN <= rad <= ARC_R_MAX:
        return None
    angs = [math.atan2(p[1] - cy, p[0] - cx) for p in pts]
    steps = [(b - a + math.pi) % (2 * math.pi) - math.pi for a, b in zip(angs, angs[1:])]
    if not all(st < -1e-9 for st in steps) and not all(st > 1e-9 for st in steps):
        return None
    sweep = abs(sum(steps))
    if sweep > ARC_MAX_SWEEP + 1e-9:
        return None
    if any(abs(math.hypot(p[0] - cx, p[1] - cy) - rad) > ARC_TOL_MM for p in pts):
        return None
    # Z against the angle travelled (a helix or flat), and no chord standing off the arc by more than ARC_SAG_MM
    z0, dz, acc = pts[0][2], pts[-1][2] - pts[0][2], 0.0
    for p, st in zip(pts[1:], steps):
        acc += abs(st)
        if abs(p[2] - (z0 + dz * acc / sweep)) > ARC_TOL_MM:
            return None
        if rad * (1 - math.cos(abs(st) / 2)) > ARC_SAG_MM:
            return None
    return cx, cy, steps[0] < 0, sweep


def fit_arcs(ops: list) -> list:
    """Runs of fed straight moves that lie on a circle become one Arc each. The start of a run is
    where the previous op left the tool; a Speed, Drill or rapid ends a run. The planner slows the
    feed a few percent segment by segment around a corner (deflection-bound); segments whose feeds
    are within ARC_FEED_SPREAD of each other still make one arc, at the slowest of them, so the arc
    is never fed faster than any segment it replaces."""
    out: list = []
    pos = None
    i, n = 0, len(ops)
    fed = lambda o: isinstance(o, Move) and not o.rapid  # noqa: E731
    while i < n:
        op = ops[i]
        if not fed(op) or pos is None:
            out.append(op)
            pos = _end(op, pos)
            i += 1
            continue
        best, j, lo, hi = None, i + ARC_MIN_SEGS - 1, op.feed, op.feed
        while j < n and all(fed(o) for o in ops[i:j + 1]):
            lo2, hi2 = min(lo, *(o.feed for o in ops[i:j + 1])), max(hi, *(o.feed for o in ops[i:j + 1]))
            if hi2 > lo2 * (1 + ARC_FEED_SPREAD):
                break
            if _arc_through([pos] + [(o.x, o.y, o.z) for o in ops[i:j + 1]]) is None:
                break
            best, lo, hi = j, lo2, hi2
            j += 1
        if best is None:
            out.append(op)
            pos = (op.x, op.y, op.z)
            i += 1
            continue
        cx, cy, cw, _ = _arc_through([pos] + [(o.x, o.y, o.z) for o in ops[i:best + 1]])
        e = ops[best]
        out.append(Arc(e.x, e.y, e.z, cx, cy, cw, lo))
        pos = (e.x, e.y, e.z)
        i = best + 1
    return out


def _end(op, pos):
    if isinstance(op, (Move, Arc)):
        return (op.x, op.y, op.z)
    if isinstance(op, Drill):
        x, y = op.points[-1]
        return (x, y, op.r)
    return pos


def _cycle_drill(c: dict) -> Drill:
    return Drill(str(c["cycle"]), ((float(c["x"]), float(c["y"])),), float(c["z"]), float(c["r"]), float(c["feed"]),
                 float(c["peck"]) if c.get("peck") else None, str(c.get("retract") or "r"))


def _drill_at(m: list[Move], i: int) -> Drill | None:
    if i + 2 >= len(m):
        return None
    a, b, c = m[i], m[i + 1], m[i + 2]
    if not all(isinstance(o, Move) for o in (a, b, c)):
        return None
    same = all(math.isclose(p.x, a.x, abs_tol=1e-6) and math.isclose(p.y, a.y, abs_tol=1e-6) for p in (b, c))
    out_fast = c.rapid or c.feed in _RAPIDS  # the retract starts in the hole, so it is a G1 at a rapid feed
    if not (a.rapid and not b.rapid and out_fast and same):
        return None
    if not (a.z > 0 and b.z < 0 and math.isclose(c.z, a.z, abs_tol=1e-6)):
        return None
    return Drill("G81", ((a.x, a.y),), b.z, a.z, b.feed, retract="r")


def map_tools(parts: list[JobPart], given: dict[str, int], control_tools: dict) -> dict[str, int]:
    """plan tool key -> control tool number. given wins; else by diameter (one match only)."""
    out: dict[str, int] = {}
    for p in parts:
        if p.tool_key in out:
            continue
        if p.tool_key in given:
            out[p.tool_key] = int(given[p.tool_key])
            continue
        tn = re.fullmatch(r"T(\d+)", p.tool_key)  # a tool from the control's own table: its number
        if tn and tn.group(1) in (control_tools or {}):
            out[p.tool_key] = int(tn.group(1))
            continue
        hits = sorted(int(n) for n, t in (control_tools or {}).items()
                      if t.get("diameter_mm") and abs(float(t["diameter_mm"]) - p.diameter_mm) <= DIA_MATCH_MM)
        if not control_tools:  # nothing read from the control (a Haas not connected, or never read)
            raise PostError(f"pick the tool number for {p.tool_name} ({p.diameter_mm:.3f} mm): OtterCNC has no "
                            "tool table from this control to match it against")
        if len(hits) != 1:
            why = "no tool" if not hits else f"tools {', '.join(f'T{h}' for h in hits)}"
            raise PostError(f"pick the tool number for {p.tool_name} ({p.diameter_mm:.3f} mm): {why} in the "
                            "control's tool table match its diameter")
        out[p.tool_key] = hits[0]
    return out


class NeedRpm(PostError):
    """The plan does not say the spindle speed for a tool: the person gives one."""

    def __init__(self, part: JobPart) -> None:
        super().__init__(f"spindle speed unknown for {part.tool_name}: give one")
        self.tool_key = part.tool_key


def tool_rpm(p: JobPart, given: dict[str, float]) -> float:
    """The tool's starting speed: the person's, else the plan's first. A plan that changes speed
    within one tool gets S words where it changes (ops_from_segs), unless the person gave one."""
    if p.tool_key in given and given[p.tool_key]:
        return float(given[p.tool_key])
    first = next((r for r in (p.rpms() or ()) if r), None)
    if not first:
        raise NeedRpm(p)
    return first


def plan_tools(job_dirs: list[Path]) -> list[dict]:
    """What the plan says per tool, before any choice: for the Cut page's rows (rpm None = unknown)."""
    out, seen = [], set()
    for d in job_dirs:
        p = read_job(Path(d))
        if p.tool_key in seen:
            continue
        seen.add(p.tool_key)
        rs = sorted({r for r in (p.rpms() or ()) if r})
        out.append({"plan_tool": p.tool_key, "name": p.tool_name, "diameter_mm": p.diameter_mm,
                    "rpm": rs[0] if rs else None, "rpms": rs})
    return out


def plan_meta(job_dirs: list[Path]) -> dict:
    """The plan's own name and the machine it was made for (first job folder that says)."""
    parts = [read_job(Path(d)) for d in job_dirs]
    name = next((p.name for p in parts if p.name), "")
    machines = sorted({p.machine for p in parts if p.machine})
    return {"name": name, "machines": machines}


def build_program(job_dirs: list[Path], *, name: str, number: int, units: str = "mm",
                  work_offset: str = "G54", tool_map: dict | None = None, rpm: dict | None = None,
                  coolant: str = "flood", control_tools: dict | None = None, max_rpm: float | None = None,
                  stamp: str = "", notes: tuple = (), optional_stop: bool = True) -> Program:
    parts = [read_job(Path(d)) for d in job_dirs]
    if not parts:
        raise PostError("the job has no programs yet: write it first")
    nums = map_tools(parts, {str(k): v for k, v in (tool_map or {}).items()}, control_tools or {})
    given = {str(k): v for k, v in (rpm or {}).items()}
    blocks = tuple(ToolBlock(nums[p.tool_key], p.diameter_mm, tool_rpm(p, given),
                             ops_from_segs(p.segs, None if given.get(p.tool_key) else p.rpms(), p.tags(), p.cycles),
                             coolant, p.tool_name, p.tool_key, p.does()) for p in parts)
    return Program(name, int(number), blocks, units, work_offset, max_rpm=max_rpm, stamp=stamp, optional_stop=optional_stop,
                   notes=tuple(notes) or setup_notes(parts[0], units, work_offset))


def setup_notes(p: JobPart, units: str, work_offset: str) -> tuple:
    """The header lines a machinist reads before he loads it: the blank, and where the work offset
    is (the plan's zero, intent/emit: the stock's front-left corner on its top face)."""
    if not p.stock:
        return (f"{work_offset} X0 Y0 STOCK FRONT LEFT CORNER, Z0 STOCK TOP",)
    k, d = (1 / 25.4, 3) if units == "inch" else (1.0, 1)
    x, y, z, mat = p.stock
    return (f"STOCK {x * k:.{d}f} X {y * k:.{d}f} X {z * k:.{d}f} {mat}".strip(),
            f"{work_offset} X0 Y0 STOCK FRONT LEFT CORNER, Z0 STOCK TOP")


def cut_map(job_dirs: list[Path], tool_numbers: dict[str, int]) -> list[dict]:
    """Per cutting move: where, how deep and how wide, from explain.json (work coordinates, mm).
    Moves whose explain segments do not line up are left out (never guessed)."""
    rows = []
    for d in job_dirs:
        p = read_job(Path(d))
        prev = None
        for s, e in zip(p.segs, p.explain):
            if prev is not None and e.get("kind") == "cut" and e.get("ap_mm") and e.get("ae"):
                rows.append({"a": [round(v, 4) for v in prev], "b": [round(s.x, 4), round(s.y, 4), round(s.z, 4)],
                             "feed_mm_min": float(e.get("feed") or s.f), "ap_mm": float(e["ap_mm"]),
                             "ae_frac": float(e["ae"]), "diameter_mm": p.diameter_mm, "rpm": e.get("rpm"),
                             "tool": tool_numbers.get(p.tool_key), "plan_tool": p.tool_key, "material": p.material})
            prev = (s.x, s.y, s.z)
    return rows
