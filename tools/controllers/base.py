"""What every Grbl-family controller adapter shares: the capability descriptor, the status
report, line classification and the checks a line must pass before it goes on the wire.

Written from the protocol documents (Grbl 1.1 interface.md, grblHAL report.c field list,
FluidNC Report.cpp state names), not from their code. Every behaviour that came from a bug
report names it; see docs/prior-art/firmware-failures.md for the full entries.
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Mapping

Point = tuple[float, ...]


class LineRefused(ValueError):
    """A line that must not be sent to this controller as it stands."""


@dataclass(frozen=True)
class Capabilities:
    family: str  # "grbl11" | "grblhal" | "fluidnc"
    axes: tuple[str, ...]
    homing: bool
    homing_single_axis: bool  # $HX etc.
    probing: tuple[str, ...]  # G38.x variants accepted
    jog: bool
    jog_cancel: bool
    # Grbl 1.1: 0x85 empties the planner but NOT the serial RX buffer, so a $J= already sent
    # and not yet answered still runs after the cancel (gnea/grbl#837, #423, #95).
    jog_cancel_flushes_rx: bool
    overrides: frozenset[str]  # "feed" | "rapid" | "spindle"
    spindle: bool
    laser_mode: bool
    coolant: tuple[str, ...]  # "flood" | "mist"
    tool_change: str  # "none" | "manual" (M6 pauses in state Tool, ack byte) | "macro"
    buffer_model: str  # "char-count": RX byte budget; "line": one line in flight
    rx_buffer_bytes: int
    planner_blocks: int
    max_line_chars: int
    status_fields: frozenset[str]
    realtime: Mapping[str, bytes]  # name -> byte. Never shared between families (see sanitize)
    transports: tuple[str, ...]  # "serial" | "telnet" | "websocket"
    critical_alarms: frozenset[int]  # alarms that only a reset clears
    status_in_critical_alarm: bool  # Grbl 1.1 answers nothing, not even '?' (gnea/grbl#224, #205)
    resume_in_hold_decel: bool  # '~' acted on while Hold:1 (Grbl 1.1: dropped)
    reset_on_open: bool  # Arduino-style auto reset on port open (gnea/grbl#160, #731)
    boots_in_alarm: bool  # homing enabled + init lock
    backlash_comp: bool
    extras: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}))

    def rt(self, name: str) -> bytes:
        try:
            return self.realtime[name]
        except KeyError:
            raise LineRefused(f"{self.family} has no realtime command {name!r}") from None

    def with_(self, **kw) -> "Capabilities":
        return replace(self, **kw)


# ---------------------------------------------------------------- status reports
_NUMS = re.compile(r"-?\d+(?:\.\d+)?")
STATES = ("Idle", "Run", "Hold", "Jog", "Alarm", "Door", "Check", "Home", "Sleep", "Tool")


@dataclass(frozen=True)
class StatusReport:
    state: str  # base state ("Hold", "Alarm", ...)
    sub: int | None  # Hold:0/1, Door:0-3, grblHAL Alarm:<code>
    mpos: Point | None
    wpos: Point | None
    wco: Point | None
    fields: Mapping[str, str]  # every field as sent, unknown ones included
    raw: str

    def num(self, key: str) -> tuple[float, ...] | None:
        v = self.fields.get(key)
        return None if v is None else tuple(float(x) for x in _NUMS.findall(v))

    @property
    def bf(self) -> tuple[int, ...] | None:
        v = self.num("Bf")
        return None if v is None else tuple(int(x) for x in v)

    @property
    def ln(self) -> int | None:
        v = self.num("Ln")
        return None if not v else int(v[0])

    @property
    def ov(self) -> tuple[int, ...] | None:
        v = self.num("Ov")
        return None if v is None else tuple(int(x) for x in v)

    @property
    def pins(self) -> str:
        return self.fields.get("Pn", "")

    @property
    def alarm_code(self) -> int | None:
        return self.sub if self.state == "Alarm" else None

    @property
    def hold_complete(self) -> bool:
        return self.state == "Hold" and self.sub == 0


def parse_status(line: str) -> StatusReport | None:
    """<State[:n]|MPos:..|WPos:..|...> -> StatusReport. Any number of axes; WPos-only reports
    (Grbl $10=0) keep mpos None rather than guessing; a two-digit sub-state (grblHAL
    "Alarm:11", homing required) parses. None for anything that is not a status report."""
    s = line.strip()
    if not (s.startswith("<") and s.endswith(">")):
        return None
    parts = s[1:-1].split("|")
    head = parts[0]
    base, _, sub = head.partition(":")
    if base not in STATES:
        return None
    try:
        sub_n = int(sub) if sub else None
    except ValueError:
        return None
    fields: dict[str, str] = {}
    for p in parts[1:]:
        k, _, v = p.partition(":")
        fields[k] = v

    def pt(k: str) -> Point | None:
        if k not in fields:
            return None
        vals = tuple(float(x) for x in fields[k].split(",") if x != "")
        return vals or None
    try:
        return StatusReport(base, sub_n, pt("MPos"), pt("WPos"), pt("WCO"),
                            MappingProxyType(fields), s)
    except ValueError:
        return None


class StatusTracker:
    """Grbl sends WCO only every 10-30 reports (and at once after an offset change), so the
    host keeps the last one. Machine position from a WPos-only report needs it; until one has
    been seen the machine position is unknown (None), never WPos passed off as MPos.
    (gnea/grbl#33: a stale WCO after a units change gave wrong work positions.)"""

    def __init__(self) -> None:
        self.wco: Point | None = None
        self.last: StatusReport | None = None

    def feed(self, rep: StatusReport) -> StatusReport:
        if rep.wco is not None:
            self.wco = rep.wco
        mpos, wpos = rep.mpos, rep.wpos
        if mpos is None and wpos is not None and self.wco is not None and len(self.wco) == len(wpos):
            mpos = tuple(round(w + o, 4) for w, o in zip(wpos, self.wco))
        if wpos is None and mpos is not None and self.wco is not None and len(self.wco) == len(mpos):
            wpos = tuple(round(m - o, 4) for m, o in zip(mpos, self.wco))
        out = replace(rep, mpos=mpos, wpos=wpos, wco=rep.wco or self.wco)
        self.last = out
        return out

    def forget_offsets(self) -> None:
        """After a reset or a units change ($13): the cached WCO may no longer hold."""
        self.wco = None


# ---------------------------------------------------------------- lines from the controller
_ERR = re.compile(r"^error:(\d+)$", re.I)
_ALARM = re.compile(r"^ALARM:(\d+)$", re.I)


@dataclass(frozen=True)
class Incoming:
    kind: str  # ok | error | alarm | status | msg | feedback | banner | setting | other
    code: int | None
    text: str
    status: StatusReport | None = None


def classify(line: str) -> Incoming:
    s = line.strip()
    if s == "ok":
        return Incoming("ok", None, s)
    if m := _ERR.match(s):
        return Incoming("error", int(m.group(1)), s)
    if m := _ALARM.match(s):
        return Incoming("alarm", int(m.group(1)), s)
    if s.startswith("<"):
        rep = parse_status(s)
        return Incoming("status" if rep else "other", None, s, rep)
    if s.startswith("[MSG:"):
        return Incoming("msg", None, s)
    if s.startswith("["):
        return Incoming("feedback", None, s)
    if s.startswith(("Grbl ", "GrblHAL ")):
        return Incoming("banner", None, s)
    if re.match(r"^\$[\w/]+=", s):
        return Incoming("setting", None, s)
    return Incoming("other", None, s)


# ---------------------------------------------------------------- lines to the controller
REALTIME_ASCII = frozenset("?!~")


def sanitize(line: str, caps: Capabilities) -> str:
    """The line exactly as it will be sent, or LineRefused.

    - one line: no CR/LF inside;
    - no realtime characters anywhere, comments included: Grbl acts on '!', '?', '~' the
      moment they arrive, wherever they sit in a line (gnea/grbl#916, a '!' in a comment
      held the machine);
    - nothing outside printable ASCII: every byte >= 0x80 is a realtime command, and which one
      depends on the firmware (0x87 is "status report all" on grblHAL and "run macro 0" on
      FluidNC; a UTF-8 character is two such bytes, gnea/grbl#162);
    - fits the controller's line buffer (Grbl 1.1: 80 chars, error:11 and the line dropped)
      and its RX buffer (a line longer than the char-counting budget can never be sent)."""
    if "\n" in line or "\r" in line:
        raise LineRefused("one line at a time")
    s = line.strip()
    if not s:
        raise LineRefused("empty line")
    bad = sorted({c for c in s if c in REALTIME_ASCII})
    if bad:
        raise LineRefused(f"realtime character {bad[0]!r} inside a line would act at once on "
                          f"{caps.family}; strip comments first")
    for c in s:
        o = ord(c)
        if o < 0x20 or o >= 0x7F:
            raise LineRefused(f"byte 0x{o:02X} is not printable ASCII: on {caps.family} it could "
                              "be taken as a realtime command")
    if len(s) + 1 > caps.max_line_chars:
        raise LineRefused(f"{len(s)} chars: over {caps.family}'s {caps.max_line_chars - 1}-char line buffer")
    if caps.buffer_model == "char-count" and len(s) + 1 > caps.rx_buffer_bytes:
        raise LineRefused(f"{len(s) + 1} bytes: over the {caps.rx_buffer_bytes}-byte RX buffer")
    return s


# ---------------------------------------------------------------- the interface
class Controller(ABC):
    """One firmware family behind one interface (PLATFORM.md, machine node). Adapters model
    their controller's quirks; the safety kernel (policy, watchdog) stays above this layer."""

    caps: Capabilities

    @abstractmethod
    def status(self, timeout: float = 2.0) -> StatusReport: ...

    @abstractmethod
    def send(self, line: str, timeout: float = 15.0) -> str: ...

    @abstractmethod
    def realtime(self, name: str) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    # common verbs, built from the three above
    def hold(self) -> None:
        self.realtime("feed_hold")

    def resume(self) -> None:
        self.realtime("cycle_start")

    def jog_cancel(self) -> None:
        if not self.caps.jog_cancel:
            raise LineRefused(f"{self.caps.family} has no jog cancel")
        self.realtime("jog_cancel")

    def describe_error(self, code: int) -> str:
        from controllers.codes import error_text
        return error_text(self.caps.family, code)

    def describe_alarm(self, code: int) -> str:
        from controllers.codes import alarm_text
        return alarm_text(self.caps.family, code)
