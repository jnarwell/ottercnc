"""controllers.firmsim's dialects (grblHAL, FluidNC) with the machine's mechanics under them.

FirmwareSim is the protocol (RX buffer, planner, holds, alarms, per-dialect status); this adds what
SimGrbl has for Grbl 1.1, so the same bench and Learn tests run on it:

  - every finished block passes through the machine model's AxisDrive (machine_model), so
    `carriage(axis)` is where the tool really is (lost motion, run lag, overtravel, scatter, the
    drive type's periodic and pitch error; following lag while a servo axis moves);
  - `blocks` (the profiles still to run), `params`, `drives`: what the bench's gauges read;
  - a probe input (`probe`: contact(x, y, z), begin()) sampled along G38.2 / G38.3 moves as the tool
    moves; at the trip PRB carries the trip position and the axes slow to a stop past it at the
    axis' acceleration; ALARM:4 when the input is already on, G38.2 ALARM:5 on a miss;
  - `$$` reports the machine's settings (steps, rates, accelerations, travel, $20-$22).
Without a probe object firmsim's own probe_at planes are used, as before.
"""
from __future__ import annotations

import math

from controllers.firmsim import AXES, FirmwareSim, SimConfig
from controllers.planner import Move, quantize
from machine_model import AxisDrive, MachineParams
from simgrbl import settings_of

PROBE_STEP_MM = 0.001  # how finely the probe input is sampled along the move (Grbl checks every step)


class MechFirmware(FirmwareSim):
    def __init__(self, cfg: SimConfig, params: MachineParams, seed: int = 0, **kw) -> None:
        self.params = params
        self.drives = {a.name: AxisDrive(a, seed=seed + i) for i, a in enumerate(params.axes)}
        self.probe = None
        self.settings = settings_of(params)
        self.hold_decel_s = 0.0  # the sim API sets it; firmsim's own hold already decelerates
        self._fed: set[int] = set()
        self._probe_pending: dict | None = None
        super().__init__(cfg, **kw)

    # ------------------------------------------------------------ mechanics
    def _feed_drive(self, end, feed: float, t: float) -> None:
        for a, v in zip(AXES, end):
            self.drives[a].move_to(float(v), feed, t)

    def _advance(self) -> None:
        r = self.run
        super()._advance()
        now = self.clock()
        if r is not None and (self.hold is None or self.run is None):
            for p, t0, mv in zip(r.profiles, r.t0, r.moves):
                if t0 + p.duration <= now and id(p) not in self._fed:
                    self._fed.add(id(p))
                    self._feed_drive(p.end, mv.feed_mm_min, t0 + p.duration)
        if self.run is None:
            if self._fed:
                self._fed.clear()
            self._feed_drive(self.pos, 100.0, now)  # a stop part-way (jog cancel, probe trip) lands here
            if self._probe_pending is not None:
                self._probe_done()

    @property
    def blocks(self) -> list:
        """The profiles still to run (empty at rest): what the gauges wait on."""
        if self.run is None:
            return []
        now = self.clock()
        return [p for p, t0 in zip(self.run.profiles, self.run.t0) if t0 + p.duration > now]

    def carriage(self, axis: str) -> float:
        with self.lock:
            self._advance()
            i = AXES.index(axis)
            d = self.drives[axis]
            if self.run is not None:
                lag = d.p.follow_lag_s
                if lag:
                    at = self._profile_at(self.clock() - lag)
                    if at is not None:
                        k, t = at
                        return self._point(k, self.run.profiles[k].dist_at(t))[i]
                return self.pos[i]
            return self.pos[i] + d.carriage(self.clock()) - d.motor

    # ------------------------------------------------------------ settings
    def _dollar(self, up: str) -> None:
        if up == "$$" and self.state in ("Idle", "Alarm"):
            for k in sorted(self.settings):
                v = self.settings[k]
                self._say(f"${k}={v:g}" if isinstance(v, float) else f"${k}={v}")
            self._say("ok")
            return
        super()._dollar(up)

    def _home(self) -> None:
        super()._home()
        for a, v in zip(AXES, self.pos):
            self.drives[a].motor = v

    # ------------------------------------------------------------ probing along the move
    def _probe(self, axes: dict, feed: float, absolute: bool, g: list[float]) -> None:
        if self.probe is None:
            return super()._probe(axes, feed, absolute, g)
        start = list(self.pos)
        target = list(start)
        for k, v in axes.items():
            i = AXES.index(k)
            target[i] = v if absolute else start[i] + v
        self.probe.begin()
        if self.probe.contact(*start):
            self._alarm(4)
            return
        L = math.dist(start, target)
        trip = None
        n = max(1, int(L / PROBE_STEP_MM))
        for j in range(1, n + 1):
            p = [s + (e - s) * j / n for s, e in zip(start, target)]
            if self.probe.contact(*p):
                trip = list(quantize(tuple(p), self.cfg.axes))
                break
        if trip is None:
            end = list(target)
        else:  # slow to a stop past the trip at the move's acceleration (Grbl: the machine ends past it)
            v = min(feed, min(a.max_rate_mm_min for a in self.cfg.axes)) / 60.0
            acc = min(a.accel_mm_s2 for i, a in enumerate(self.cfg.axes) if target[i] != start[i]) if L else 1.0
            d = v * v / (2 * acc)
            u = [(e - s) / L for s, e in zip(start, target)] if L else [0.0] * 3
            end = [q + uu * d for q, uu in zip(trip, u)]
        self._enqueue([tuple(end)], feed, False, "G38 probe")
        self._probe_pending = {"trip": trip, "end": end, "kind": "38.2" if 38.2 in g else "38.3"}
        self.sync_line = "G38"  # the ok waits for the move to finish (_pump), PRB just before it
        if self.run is None:
            self._probe_done()

    def _probe_done(self) -> None:
        pp, self._probe_pending = self._probe_pending, None
        at = pp["trip"] if pp["trip"] is not None else list(quantize(tuple(pp["end"]), self.cfg.axes))
        prb = ",".join(f"{v:.3f}" for v in at)
        if pp["trip"] is None and pp["kind"] == "38.2":  # Grbl: ALARM:5, then the PRB report and ok
            self.sync_line = None
            self._alarm(5)
            self._say(f"[PRB:{prb}:0]")
            self._say("ok")
            return
        self._say(f"[PRB:{prb}:{1 if pp['trip'] is not None else 0}]")

    def _status(self) -> str:
        s = super()._status()
        extra = self._extra_axes() if hasattr(self, "_extra_axes") else ""
        if not extra:
            return s
        import re
        return re.sub(r"((?:MPos|WPos):-?[\d.]+,-?[\d.]+,-?[\d.]+)", lambda m: m.group(1) + extra, s, count=1)

    def _extra_axes(self) -> str:
        return ""


__all__ = ["MechFirmware", "Move"]
