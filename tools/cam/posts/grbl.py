"""The router dialect behind the Post interface: cam.gcode.write, unchanged.

Grbl-safe output only (G21 G90 G1, rapids as G1, no spindle, tool or coolant words): a Program
with more than one tool, a drilling cycle or inch units is refused rather than approximated.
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
                raise PostError("the router runner has no canned cycles")
            if isinstance(op, (Arc, Speed)):
                raise PostError("the router runner takes straight moves at one dial setting only")
            moves.append((op.x, op.y, op.z, RAPID_XY if op.rapid else op.feed))
        return gcode.write(p.name, moves, list(p.notes))

    def filename(self, program: Program) -> str:
        return "job.nc"
