"""Work offsets, tool length offsets and probe results: one immutable state, one source of truth.

Semantics follow the RS274/NGC behaviour LinuxCNC documents (docs/src/gcode/g-code.adoc:
G10 L1/L2/L20, G43/G43.1/G49, G92/G92.1, G38.n; docs/src/gcode/overview.adoc numbered
parameters), reimplemented here; no LinuxCNC code copied. Studio needs it in three places:
posting programs for LinuxCNC-class controllers, checking what such a program will do in
the simulator, and our own sender's work zero / BitSetter tool length.

The design answers failures in LinuxCNC's history:
  #4918 (open, 2026-11): G10's P integer check let P1.6 through and edited the wrong system.
        -> `_system()` refuses any P that is not within 1e-4 of an integer, both signs.
  #2908, #2745 (open): an abort cleared G92/G52 from the display but left it active, and the
        DRO and the interpreter disagreed. -> the state is a single frozen value; the display
        and motion both read it; `abort()` returns the state the next move will really use.
  #4159, #4216 (2026): probe results come in work coordinates with or without TLO depending on
        whether G43 is active, and the meaning of #5401-#5409 changed under users (725231f34)
        and was changed back. -> a probe result is kept in MACHINE coordinates and converted on
        request; applied TLO and the loaded tool's stored offset are separate fields.
  #3816/#3842 (2026): G43 refused for a tool whose offsets were all zero. -> "TLO active" is a
        flag, not "offset != 0".
  #30 (2016): G53 moved wrong with G92 + rotation. -> G53 targets are machine coordinates,
        nothing applied.
  bf4fb9c24 (2009): probe results must be the feedback position with backlash comp removed
        and from the current servo cycle -> `probe()` takes the TRIP position (tool frame),
        never the stop position after deceleration (`probe_overtravel`).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

AXES = "XYZ"
Vec = tuple[float, float, float]
ZERO: Vec = (0.0, 0.0, 0.0)
P_TOL = 1e-4


class OffsetError(ValueError):
    pass


def _add(a: Vec, b: Vec) -> Vec:
    return tuple(x + y for x, y in zip(a, b))


def _sub(a: Vec, b: Vec) -> Vec:
    return tuple(x - y for x, y in zip(a, b))


def _rot(v: Vec, deg: float) -> Vec:
    if not deg:
        return v
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return (c * v[0] - s * v[1], s * v[0] + c * v[1], v[2])


@dataclass(frozen=True)
class Tool:
    number: int
    z_offset: float  # stored length offset (tool table)
    diameter: float = 0.0


@dataclass(frozen=True)
class State:
    systems: tuple[Vec, ...] = (ZERO,) * 9  # G54..G59.3 origins in machine coordinates
    rotations: tuple[float, ...] = (0.0,) * 9  # XY rotation per system, degrees CCW
    active: int = 1  # 1 = G54
    g92: Vec = ZERO
    g92_on: bool = False
    tlo: Vec = ZERO  # applied tool length offset
    tlo_on: bool = False
    tools: tuple[Tool, ...] = ()
    loaded: int = 0  # tool in the spindle (M6)
    probe_machine: Vec | None = None  # last probe trip point, machine coordinates
    probe_ok: bool = False

    # -- frames
    def origin(self) -> Vec:
        o = self.systems[self.active - 1]
        return _add(o, self.g92) if self.g92_on else o

    def to_machine(self, work: Vec) -> Vec:
        """Programmed (work) point -> machine point the controlled point must reach."""
        rotated = _rot(work, self.rotations[self.active - 1])
        m = _add(self.origin(), rotated)
        return _add(m, self.tlo) if self.tlo_on else m

    def to_work(self, machine: Vec) -> Vec:
        m = _sub(machine, self.tlo) if self.tlo_on else machine
        return _rot(_sub(m, self.origin()), -self.rotations[self.active - 1])

    def tool(self, n: int) -> Tool:
        for t in self.tools:
            if t.number == n:
                return t
        raise OffsetError(f"tool {n} not in the tool table")

    # -- probe results, both frames, independent of whether TLO is on (#4159)
    def probe_in_work(self) -> Vec:
        if self.probe_machine is None:
            raise OffsetError("no probe result")
        return self.to_work(self.probe_machine)


def _system(p: float | None, st: State) -> int:
    """G10 P: 0 = active, 1..9. Strictly an integer (#4918)."""
    if p is None:
        raise OffsetError("G10 needs P")
    n = round(p)
    if abs(p - n) > P_TOL:
        raise OffsetError(f"G10 P{p:g}: not an integer")
    if not 0 <= n <= 9:
        raise OffsetError(f"G10 P{p:g}: not 0..9")
    return st.active if n == 0 else int(n)


def _merge(old: Vec, words: dict[str, float]) -> Vec:
    return tuple(words.get(a, old[i]) for i, a in enumerate(AXES))


def g10_l2(st: State, p: float, words: dict[str, float], r: float | None = None) -> State:
    """Set system P's origin to the given machine values (axes not given keep theirs)."""
    k = _system(p, st)
    systems = list(st.systems)
    systems[k - 1] = _merge(systems[k - 1], words)
    rots = list(st.rotations)
    if r is not None:
        rots[k - 1] = r
    return replace(st, systems=tuple(systems), rotations=tuple(rots))


def g10_l20(st: State, p: float, words: dict[str, float], machine_now: Vec) -> State:
    """Set system P's origin so that the CURRENT position reads `words` in it (G92 and TLO in
    force stay in force: the new origin is computed through them)."""
    k = _system(p, st)
    systems = list(st.systems)
    m = _sub(machine_now, st.tlo) if st.tlo_on else machine_now
    g92 = st.g92 if st.g92_on else ZERO
    new = list(systems[k - 1])
    for i, a in enumerate(AXES):
        if a in words:
            new[i] = m[i] - g92[i] - words[a]
    systems[k - 1] = tuple(new)
    return replace(st, systems=tuple(systems))


def g10_l1(st: State, p: float, z: float, diameter: float | None = None) -> State:
    """Tool table entry P: stored offset. Does NOT change the applied TLO (725231f34 semantics:
    applied and stored are different things)."""
    n = round(p)
    if abs(p - n) > P_TOL or n < 1:
        raise OffsetError(f"G10 L1 P{p:g}: not a tool number")
    tools = [t for t in st.tools if t.number != n]
    old = next((t for t in st.tools if t.number == n), None)
    tools.append(Tool(int(n), z, diameter if diameter is not None else (old.diameter if old else 0.0)))
    return replace(st, tools=tuple(sorted(tools, key=lambda t: t.number)))


def m6(st: State, n: int) -> State:
    st.tool(n) if n else None
    return replace(st, loaded=n)  # loading a tool does not apply its offset


def g43(st: State, h: int | None = None) -> State:
    n = st.loaded if h is None else h
    t = st.tool(n) if n else Tool(0, 0.0)
    return replace(st, tlo=(0.0, 0.0, t.z_offset), tlo_on=True)  # zero offset is still "on" (#3816)


def g43_1(st: State, z: float) -> State:
    return replace(st, tlo=(0.0, 0.0, z), tlo_on=True)


def g49(st: State) -> State:
    return replace(st, tlo=ZERO, tlo_on=False)


def g92(st: State, words: dict[str, float], machine_now: Vec) -> State:
    """Make the current point read `words` by a G92 shift on top of the active system."""
    m = _sub(machine_now, st.tlo) if st.tlo_on else machine_now
    base = st.systems[st.active - 1]
    old = st.g92 if st.g92_on else ZERO
    new = tuple(m[i] - base[i] - words[a] if a in words else old[i] for i, a in enumerate(AXES))
    return replace(st, g92=new, g92_on=True)


def g92_1(st: State) -> State:
    return replace(st, g92=ZERO, g92_on=False)


def select(st: State, system: int) -> State:
    if not 1 <= system <= 9:
        raise OffsetError(f"coordinate system {system}")
    return replace(st, active=system)


def g53_target(words: dict[str, float], machine_now: Vec) -> Vec:
    """G53: the words ARE machine coordinates; no offset, rotation, G92 or TLO (#30)."""
    return _merge(machine_now, words)


def probe(st: State, trip_tool_machine: Vec | None) -> State:
    """Record a probe: the TRIP point in machine coordinates of the controlled point (tool
    side of any lost-motion band; motor reading converted by the caller), or None = no
    contact."""
    if trip_tool_machine is None:
        return replace(st, probe_ok=False)
    return replace(st, probe_machine=trip_tool_machine, probe_ok=True)


def probe_overtravel(feed_mm_min: float, accel_mm_s2: float) -> float:
    """How far past the trip point the machine stops (mm): v^2 / 2a. Stop position != result."""
    v = feed_mm_min / 60.0
    return v * v / (2 * accel_mm_s2)


def abort(st: State, keep_g92: bool = True) -> State:
    """After an abort the next move uses exactly this state; there is no hidden copy (#2908).
    keep_g92 mirrors LinuxCNC's G92 persistence option (DISABLE_G92_PERSISTENCE, 566e655f0)."""
    return st if keep_g92 else g92_1(st)


@dataclass(frozen=True)
class Display:
    """What a UI shows: computed from the state, never stored next to it."""
    work: Vec
    machine: Vec
    g92_on: bool
    tlo_on: bool
    system: int
    extras: dict = field(default_factory=dict)


def display(st: State, machine_now: Vec) -> Display:
    return Display(st.to_work(machine_now), machine_now, st.g92_on, st.tlo_on, st.active)
