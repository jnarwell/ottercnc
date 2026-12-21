"""Calibration ladders for the cutting model (2026-12-19).

Chatter ladder: one full-width slot whose depth rises linearly from 0 to `depth` along its
length, at a fixed feed. Cut once per spindle dial (the dial is set by hand). Where the cut
turns unstable (sound: chatter detector; part: finish turns rough) gives the stability limit
(depth) at that spindle speed. Feed is held constant across dials so rpm is the only thing
that changes (linear stability does not depend on feed; forces do).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from cam import gcode

SAFE_Z = 3.0


def ramp_slot(x: float, y0: float, y1: float, depth: float, feed: float, plunge: float = 150.0) -> list:
    """Tool centre along Y at X = x, from y0 (Z 0) to y1 (Z -depth), straight back up, then off."""
    if depth <= 0 or y1 <= y0:
        raise ValueError("need depth > 0 and y1 > y0")
    return [(x, y0, SAFE_Z, 2000.0), (x, y0, 0.0, plunge), (x, y1, -depth, feed),
            (x, y1, SAFE_Z, 600.0)]


def write_job(out: Path, name: str, moves: list, tool: str, meta: dict) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    text = gcode.write(name, moves, ["stock 141.5x169.9x3.01 mm 6061", f"tool #{tool}",
                                     "work zero: stock lower-left corner, top face"])
    segs = gcode.parse(text)
    if min(s.z for s in segs) < -meta["max_depth"] - 1e-9:
        raise ValueError("deeper than declared")
    (out / "job.nc").write_text(text)
    (out / "dfm.txt").write_text(f"DFM: {name}: OK\n  calibration ladder; deepest {meta['max_depth']} mm "
                                 f"of the 3.01 mm plate\n")
    m = {"name": name, "stock": {"x": 141.5, "y": 169.9, "z": 3.01, "material": "6061"}, "tool": tool,
         "dfm_ok": True, "comp": False, "lines": len(text.splitlines()), **meta}
    (out / "job.json").write_text(json.dumps(m, indent=1))
    return m


# ---------------------------------------------------------------- steel depth x chip-load ladder
STEEL_DEPTHS = (0.05, 0.1, 0.2, 0.3, 0.5)  # mm, ascending: a staircase, stops at the first failure
STEEL_FZ = (0.010, 0.020, 0.030)            # mm per tooth, ascending within each depth
RAMP_DEG = 5.0


def steel_ladder(x0: float, y0: float, thickness: float, rpm: float = 10913.0, flutes: int = 3,
                 slot_len: float = 15.0, pitch_x: float = 22.0, pitch_y: float = 11.0) -> tuple[list, list, list]:
    """Rows = depth (front to back), columns = chip load (left to right), one slot each along +X.
    Each slot ramps in at RAMP_DEG then runs flat. Returns (moves, pause_after_row_index, cells)."""
    depths = [d for d in STEEL_DEPTHS if d <= thickness - 0.3 + 1e-9]
    if not depths:
        raise ValueError(f"plate {thickness} mm is too thin for the ladder")
    moves, pauses, cells = [], [], []
    for r, d in enumerate(depths):
        y = y0 + r * pitch_y
        for c, fz in enumerate(STEEL_FZ):
            f = round(flutes * rpm * fz)
            xs = x0 + c * pitch_x
            ramp = d / math.tan(math.radians(RAMP_DEG))
            if ramp > slot_len - 5:
                raise ValueError("slot too short for the ramp")
            moves += [(xs, y, SAFE_Z, 2000.0), (xs, y, 0.0, 300.0), (xs + ramp, y, -d, f),
                      (xs + slot_len, y, -d, f), (xs + slot_len, y, SAFE_Z, 600.0)]
            cells.append({"row": r + 1, "col": c + 1, "depth_mm": d, "fz_mm": fz, "feed": f,
                          "x0": xs, "x1": xs + slot_len, "y": y})
        pauses.append(len(moves))
    return moves, pauses, cells


def write_steel_job(out: Path, name: str, x0: float, y0: float, thickness: float, material: str,
                    stock_xy: tuple[float, float], dial: int = 1, rpm: float = 10913.0) -> dict:
    moves, pauses, cells = steel_ladder(x0, y0, thickness, rpm)
    out.mkdir(parents=True, exist_ok=True)
    text = gcode.write(name, moves, [f"stock {stock_xy[0]}x{stock_xy[1]}x{thickness} mm {material}",
                                     "tool #201 1/4in 3-flute carbide", f"router dial {dial}",
                                     "work zero: stock lower-left corner, top face"])
    rows = [moves[i:j] for i, j in zip([0] + pauses[:-1], pauses)]
    body = [gcode.write(name, r, []).splitlines() for r in rows]  # each row: header, G1 lines, M2
    head = text.splitlines()[:text.splitlines().index("G21 G90 G17 G94") + 1]
    outl = list(head)
    for k, rl in enumerate(body):
        g = rl[rl.index("G21 G90 G17 G94") + 1:-1]  # drop per-row header and M2
        outl += [f"(depth row {k + 1})"] + g
        if k < len(body) - 1:
            outl += ["(row done: check the bit edge and the slots, then Continue)", "M0"]
    outl.append("M2")
    ti = len(body) - 1
    text = "\n".join(outl) + "\n"
    segs = gcode.parse(text)
    deepest = max(c["depth_mm"] for c in cells)
    if min(s.z for s in segs) < -deepest - 1e-9 or max(s.x for s in segs) > stock_xy[0] or max(s.y for s in segs) > stock_xy[1]:
        raise ValueError("ladder leaves the stock or cuts deeper than planned")
    (out / "job.nc").write_text(text)
    (out / "dfm.txt").write_text(f"DFM: {name}: OK\n  steel ladder, deepest {deepest} mm of {thickness} mm; "
                                 f"pauses after each depth row\n")
    meta = {"name": name, "stock": {"x": stock_xy[0], "y": stock_xy[1], "z": thickness, "material": material},
            "tool": "201", "dfm_ok": True, "comp": False, "lines": len(text.splitlines()),
            "router_dial": dial, "rpm": rpm, "cells": cells, "pauses": ti,
            "run": "steel ladder: depth rows (front->back) x chip load (left->right), stop at first failure"}
    (out / "job.json").write_text(json.dumps(meta, indent=1))
    return meta



# ---------------------------------------------------------------- full chatter map (fresh plate)
SPIN_RPM = {1: 10913.0, 2: 13690.0, 3: 18263.0, 4: 24265.0, 5: 28563.0, 6: 31625.0}  # measured 2026-12-19


def chatter_map(box_w: float, box_h: float, depth: float = 2.0, reps: int = 2, feed: float = 900.0,
                seed: int = 20261219, tool_d: float = 6.35, wall: float = 5.0, margin: float = 4.0) -> dict:
    """Ramped full slots along Y, one per (dial, repeat), dials 1-6, left to right in a random
    order; an M0 with the dial to set before each. Slot length uses the box height (max 120)."""
    import random
    plan = [d for d in SPIN_RPM for _ in range(reps)]
    random.Random(seed).shuffle(plan)
    pitch = tool_d + wall
    # one band along the left edge: each column holds two slots end to end (front, back), so the
    # rest of the plate stays free for parts
    cols = (len(plan) + 1) // 2
    xs = [margin + tool_d / 2 + k * pitch for k in range(cols)]
    if xs[-1] + tool_d / 2 + margin > box_w:
        raise ValueError(f"{cols} columns need {xs[-1] + tool_d / 2 + margin:.1f} mm of width")
    y_lo, y_hi = margin + tool_d / 2, box_h - margin - tool_d / 2
    length = min(120.0, (y_hi - y_lo - tool_d - wall) / 2)
    if length < 50:
        raise ValueError("box too short for two useful ramps per column")
    starts = [y_lo, y_lo + length + tool_d + wall]
    slots = []
    for k, d in enumerate(plan):
        y0 = starts[k % 2]
        slots.append({"order": k + 1, "dial": d, "rpm": SPIN_RPM[d], "x": round(xs[k // 2], 3),
                      "y0": round(y0, 3), "y1": round(y0 + length, 3)})
    return {"slots": slots, "depth": depth, "feed": feed, "length": length, "seed": seed}


def write_chatter_map(out: Path, name: str, box_w: float, box_h: float, thickness: float) -> dict:
    spec = chatter_map(box_w, box_h, depth=min(2.0, thickness - 0.8))
    lines = ["(%s)" % name, f"(stock box {box_w}x{box_h}x{thickness} mm 6061; tool #201 1/4in 3-flute)",
             "(work zero: usable-box lower-left corner, top face)", "G21 G90 G17 G94", f"G1 Z{SAFE_Z:.3f} F500"]
    for s in spec["slots"]:
        lines += [f"G1 X{s['x']:.3f} Y{s['y0']:.3f} Z{SAFE_Z:.3f} F2000",
                  f"(slot {s['order']} of {len(spec['slots'])}: set the router to DIAL {s['dial']}, let it settle, then Continue)",
                  "M0",
                  f"G1 X{s['x']:.3f} Y{s['y0']:.3f} Z0.000 F150",
                  f"G1 X{s['x']:.3f} Y{s['y1']:.3f} Z{-spec['depth']:.3f} F{spec['feed']:g}",
                  f"G1 X{s['x']:.3f} Y{s['y1']:.3f} Z{SAFE_Z:.3f} F600"]
    lines.append("M2")
    text = "\n".join(lines) + "\n"
    segs = gcode.parse(text)
    if min(s.z for s in segs) < -spec["depth"] - 1e-9 or max(s.x for s in segs) > box_w or max(s.y for s in segs) > box_h:
        raise ValueError("leaves the box or cuts too deep")
    out.mkdir(parents=True, exist_ok=True)
    (out / "job.nc").write_text(text)
    (out / "dfm.txt").write_text(f"DFM: {name}: OK\n  chatter map: {len(spec['slots'])} ramped slots 0 -> "
                                 f"{spec['depth']} mm of {thickness} mm; a dial prompt before each\n")
    meta = {"name": name, "stock": {"x": box_w, "y": box_h, "z": thickness, "material": "6061"}, "tool": "201",
            "dfm_ok": True, "comp": False, "lines": len(lines), **spec,
            "run": "chatter map: dials 1-6 x 2, random order, ramp 0 -> depth along +Y at F900"}
    (out / "job.json").write_text(json.dumps(meta, indent=1))
    return meta
