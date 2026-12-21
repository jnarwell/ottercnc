"""SimGrbl with Grbl's parser state: the leftovers a sender inherits when it attaches without a
reset. Used by test_prior_art_senders.py to reproduce other senders' failures on our code.

Adds to SimGrbl: G20/G21, G90/G91, G93/G94 tracked from every line; "$G" answers "[GC:...]";
"$$" answers settings (incl. $10, $13); $13=1 reports MPos in inches; G93 plans each move at
F x length (Grbl planner.c), so the speed a line really runs at can be checked (`rates`).
"""
from __future__ import annotations

import math
import re

from simgrbl import SimGrbl

MODAL_WORD = re.compile(r"G(20|21|90|91|93|94)(?!\d|\.)")


class ModalSim(SimGrbl):
    def __init__(self, units: str = "G21", distance: str = "G90", feed_mode: str = "G94",
                 settings: dict[int, float] | None = None, **kw) -> None:
        super().__init__(**kw)
        self.units, self.distance, self.feed_mode = units, distance, feed_mode
        self.settings = {10: 1.0, 13: 0.0, **(settings or {})}
        self.rates: list[tuple[str, float]] = []  # (line, mm/min it was planned at, before caps)

    def _track(self, line: str) -> None:
        if line.startswith("$J="):
            return  # jog blocks do not change the parser state (Grbl jog.c)
        for w in MODAL_WORD.findall(line):
            g = "G" + w
            if g in ("G20", "G21"):
                self.units = g
            elif g in ("G90", "G91"):
                self.distance = g
            else:
                self.feed_mode = g

    def _length(self, line: str) -> float:
        absolute = line.startswith("G53")
        start = list(self.blocks[-1].end if self.blocks else self.pos)
        end = list(start)
        for axis, val in re.findall(r"([XYZ])(-?[\d.]+)", line):
            i = "XYZ".index(axis)
            end[i] = float(val) if absolute else start[i] + float(val)
        return math.dist(start, end)

    def _queue(self, line: str, jog: bool) -> None:
        m = re.search(r"F([\d.]+)", line)
        f = float(m.group(1)) if m else 100.0
        if not jog and self.feed_mode == "G93" and m:
            f = f * self._length(line)  # inverse time: complete the move in 1/F minutes
            line = line[:m.start()] + f"F{f:.3f}" + line[m.end():]
        self.rates.append((line, f))
        super()._queue(line, jog)

    def _status(self) -> bytes:
        raw = super()._status()
        if self.settings.get(13, 0) == 0:
            return raw
        text = raw.decode()
        m = re.search(r"MPos:([-\d.,]+)", text)
        inches = ",".join(f"{float(v) / 25.4:.4f}" for v in m.group(1).split(","))
        return (text[:m.start(1)] + inches + text[m.end(1):]).encode()

    def _write(self, data: bytes) -> None:
        if data in (b"?", b"!", b"~", b"\x18", b"\x85", b"\x90", b"\x91", b"\x92", b"\x93", b"\x94"):
            if data == b"\x18":
                self.units, self.distance, self.feed_mode = "G21", "G90", "G94"  # reset: defaults
            super()._write(data)
            return
        line = data.decode().strip().upper()
        if line == "$G":
            self.received.append(line)
            self.out.put(f"[GC:G0 G54 G17 {self.units} {self.distance} {self.feed_mode} M5 M9 T0 F0 S0]\r\n".encode())
            self.out.put(b"ok\r\n")
            return
        if line == "$$":
            self.received.append(line)
            for k, v in sorted(self.settings.items()):
                self.out.put(f"${k}={v:g}\r\n".encode())
            self.out.put(b"ok\r\n")
            return
        self._track(line)
        super()._write(data)
