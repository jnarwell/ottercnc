"""Streaming bookkeeping for the two Grbl protocols (interface.md, "Streaming Protocols"):

  send-response: one line in flight, wait for its ok. Simple, never overflows, slow over
                 high-latency links (bdring/FluidNC#930: WiFi).
  char-counting: keep the sum of unanswered line lengths (+1 for the newline) within the
                 controller's RX buffer. Every ok/error answers the OLDEST unanswered line,
                 in order; nothing else does (status reports, [MSG:], ALARM are pushes).

A line that errors does not stop the lines behind it that are already in the RX buffer: Grbl
executes them (interface.md). So the result says which lines were already in the
controller when the error came back.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from controllers.base import Incoming


@dataclass(frozen=True)
class StreamResult:
    sent: int  # lines written to the controller
    answered: int  # lines that got ok/error
    error_line: int | None  # index of the first line answered with an error
    error: str | None
    in_controller_after_error: tuple[int, ...]  # sent after the failing line, before we knew
    stopped: str | None  # why streaming stopped early ("timeout", "critical alarm ..."), or None

    @property
    def ok(self) -> bool:
        return self.error is None and self.stopped is None


class CharCounter:
    def __init__(self, rx_bytes: int) -> None:
        if rx_bytes <= 1:
            raise ValueError("RX buffer must hold at least one character and a newline")
        self.rx_bytes = rx_bytes
        self._q: deque[tuple[int, int]] = deque()  # (line index, bytes)
        self._next = 0
        self.answered = 0
        self.error: str | None = None
        self.error_line: int | None = None
        self._after: list[int] = []

    @property
    def outstanding(self) -> int:
        return len(self._q)

    @property
    def used(self) -> int:
        return sum(n for _, n in self._q)

    def fits(self, line: str) -> bool:
        return self.used + len(line) + 1 <= self.rx_bytes

    def push(self, line: str) -> int:
        if not self.fits(line):
            raise ValueError("line does not fit the RX buffer budget")
        i = self._next
        self._q.append((i, len(line) + 1))
        self._next += 1
        return i

    def answer(self, inc: Incoming) -> int:
        """An ok/error: it belongs to the oldest unanswered line. Returns that line's index."""
        if inc.kind not in ("ok", "error"):
            raise ValueError(f"{inc.kind} is not a reply")
        if not self._q:
            raise ValueError(f"unexpected {inc.text!r}: no line is waiting for a reply")
        i, _ = self._q.popleft()
        self.answered += 1
        if inc.kind == "error" and self.error is None:
            self.error, self.error_line = inc.text, i
            self._after = [j for j, _ in self._q]
        return i

    def result(self, lines: list[str], sent: int, stopped: str | None) -> StreamResult:
        return StreamResult(sent, self.answered, self.error_line, self.error, tuple(self._after), stopped)
