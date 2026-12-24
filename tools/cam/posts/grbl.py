"""The router dialect behind the Post interface: cam.gcode.write, unchanged.

Grbl-safe output only (G21 G90 G1, rapids as G1, no spindle, tool or coolant words): a Program
with more than one tool or inch units is refused rather than approximated. Grbl 1.1 has no canned
cycles (G81 / G83 / G73 are not in its G-code list), so a drilling cycle is written as the moves a
control would make for it: rapid to the hole at the clearance plane, feed from R, pecks with rapid
retracts (intent.drilling.expand, the same moves the router program of a planned hole carries).
"""
from __future__ import annotations

from cam import gcode
from cam.posts.base import Arc, Drill, Post, PostError, Program, Speed, validate
from cam.tools import RAPID_XY


class GrblPost(Post):
    name = "grbl"
    extension = ".nc"

    def write(self, program: Program) -> str:
        p = validate(program)
        if len(p.tools) != 1:
            raise PostError("the router runner has no tool change: one tool per program")
        if p.units != "mm":
            raise PostError("the router runner writes mm only")
        moves = []
        for op in p.tools[0].ops:
            if isinstance(op, Drill):
                moves += _expand(op, moves[-1] if moves else None)
                continue
            if isinstance(op, (Arc, Speed)):
                raise PostError("the router runner takes straight moves at one dial setting only")
            moves.append((op.x, op.y, op.z, RAPID_XY if op.rapid else op.feed))
        return gcode.write(p.name, moves, list(p.notes))

    def filename(self, program: Program) -> str:
        return "job.nc"


def _expand(d: Drill, at) -> list:
    """A canned cycle as straight moves (Grbl 1.1 has none): intent.drilling.expand per hole."""
    from intent.drilling import Cycle, expand
    out, pos = [], at
    for x, y in d.points:
        mv = expand(Cycle(d.cycle, x, y, d.z, d.r, d.feed, d.peck, d.retract), pos)
        out += mv
        pos = mv[-1]
    return out
