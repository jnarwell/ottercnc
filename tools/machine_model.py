"""A model of a real CNC axis, fitted from measurements, so the simulator behaves like the machine.

Layers, each from a measurement (see models/*.json for values, sources and confidence):

  controller   steps/mm quantisation, trapezoid motion (max rate, accel), Grbl 1.1f
  drive        motor position -> carriage position:
                 lost motion (play band)                      M2 reversal, x3 runs
                 cyclic error per full step / half step       M3 step loop
                 run lag: lag grows with run length            M5 excursion (mechanism unknown)
                 arrival overtravel vs feed                   M4 speed
                 slow drift                                   M6 drift
                 position noise                               M1 repeatability
                 periodic error per revolution of the driving element (screw lead, pulley or
                   pinion circumference) and cumulative pitch (scale) error   drive type (simmachine)
                 following lag while moving (servo position loop)             motor type (simmachine)
  loop         external force vs push-in (toe, stiffness, hysteresis, creep, first-cycle seating)
                                                              gauge cycles (machine + gauge + clamp in series)

Everything is in mm and seconds except where a name says um or N. The model is deterministic
given a seed; noise comes from its own Random.
"""
from __future__ import annotations

import json
import math
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path

MODELS = Path(__file__).parent / "models"


# ---------------------------------------------------------------- parameters
@dataclass(frozen=True)
class Loop:
    """Force at the tool vs commanded push past contact, for the loop that was measured."""
    stiffness_N_per_mm: float = 77.0
    toe_um: float = 20.0  # soft start: force rises as a parabola over this, then straight
    band_N: float = 4.5  # loading vs unloading gap at mid-range (hysteresis)
    seat_um: float = 25.0  # permanent set left by the first load: later loads touch this much later
    creep_frac: float = 0.018  # force lost holding still at the peak ...
    creep_tau_s: float = 10.0  # ... with this time constant


@dataclass(frozen=True)
class AxisParams:
    name: str
    steps_per_mm: float
    max_rate_mm_min: float
    accel_mm_s2: float
    travel_mm: float
    lost_motion_um: float = 0.0
    repeat_sigma_um: float = 0.0
    full_step_mm: float = 0.2
    full_step_amp_um: float = 0.0
    half_step_amp_um: float = 0.0
    trip_A_um: float = 0.0  # extra lag behind the motor after a long run in one direction ...
    trip_L_mm: float = 5.0  # ... reaching 63 % of A after this much run since the last reversal
    overtravel_um_by_feed: tuple[tuple[float, float], ...] = ()
    drift_um_per_min: float = 0.0
    loop: Loop = field(default_factory=Loop)
    # drive-type terms (simmachine.drives); 0 = absent, so a model fitted before they existed is unchanged
    rev_mm: float = 0.0  # travel per revolution of the driving element (screw lead, pulley / pinion circumference)
    periodic_amp_um: float = 0.0  # once-per-revolution error amplitude (lead variation, runout, eccentricity)
    pitch_error_um_per_m: float = 0.0  # cumulative lead / pitch error: the axis' scale is off by this
    follow_lag_s: float = 0.0  # while moving the carriage trails the command by v x this (servo loop 1/Kv)


@dataclass(frozen=True)
class MachineParams:
    name: str
    kind: str  # "router", "mill", "lathe", "printer", ...
    controller: str
    junction_deviation_mm: float
    axes: tuple[AxisParams, ...]
    sources: dict = field(default_factory=dict)

    def axis(self, name: str) -> AxisParams:
        for a in self.axes:
            if a.name == name:
                return a
        raise KeyError(name)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2))

    @staticmethod
    def load(path: Path) -> "MachineParams":
        return MachineParams.from_dict(json.loads(Path(path).read_text()))

    @staticmethod
    def from_dict(d: dict) -> "MachineParams":
        axes = []
        for a in d["axes"]:
            a = dict(a)
            a["loop"] = Loop(**a.get("loop", {}))
            a["overtravel_um_by_feed"] = tuple(tuple(p) for p in a.get("overtravel_um_by_feed", ()))
            axes.append(AxisParams(**a))
        return MachineParams(d["name"], d["kind"], d["controller"], d["junction_deviation_mm"],
                             tuple(axes), d.get("sources", {}))


def shapeoko4xl() -> MachineParams:
    return MachineParams.load(MODELS / "shapeoko4xl.json")


# ---------------------------------------------------------------- motion
@dataclass(frozen=True)
class Trapezoid:
    """One move from rest to rest: accelerate, cruise, decelerate (Grbl plans the same)."""
    dist: float  # mm, signed
    v: float  # cruise speed reached, mm/s
    a: float
    t_acc: float
    t_cruise: float

    @staticmethod
    def plan(dist: float, feed_mm_min: float, accel: float, max_rate_mm_min: float) -> "Trapezoid":
        v = min(feed_mm_min, max_rate_mm_min) / 60.0
        d = abs(dist)
        if d == 0 or v <= 0:
            return Trapezoid(dist, 0.0, accel, 0.0, 0.0)
        if v * v / accel > d:  # never reaches cruise: triangle
            v = math.sqrt(d * accel)
        t_acc = v / accel
        t_cruise = (d - v * t_acc) / v
        return Trapezoid(dist, v, accel, t_acc, max(0.0, t_cruise))

    @property
    def duration(self) -> float:
        return 2 * self.t_acc + self.t_cruise

    def at(self, t: float) -> float:
        """Distance covered (signed) t seconds after the start."""
        s = 1.0 if self.dist >= 0 else -1.0
        if t <= 0:
            return 0.0
        if t >= self.duration:
            return self.dist
        if t < self.t_acc:
            return s * 0.5 * self.a * t * t
        d_acc = 0.5 * self.a * self.t_acc ** 2
        if t < self.t_acc + self.t_cruise:
            return s * (d_acc + self.v * (t - self.t_acc))
        td = self.duration - t
        return self.dist - s * 0.5 * self.a * td * td


# ---------------------------------------------------------------- drive (motor -> carriage)
class AxisDrive:
    """Carriage position for a commanded (step-quantised) motor position.

    Call `move_to(motor_mm, feed, now)` once per completed move and `carriage(now)` to read
    where the carriage really is."""

    def __init__(self, p: AxisParams, seed: int = 0) -> None:
        self.p = p
        self.rng = random.Random(seed)
        self.motor = 0.0
        self.play = 0.0  # carriage offset inside the lost-motion band, mm
        self.trip = 0.0  # run lag, um
        self.last_dir = 0
        self.trip_len = 0.0  # mm travelled since the last reversal
        self.over = 0.0  # arrival overtravel of the last move, um
        self.noise = 0.0
        self.t0 = None  # first move time, for drift

    def _cyclic_um(self, motor: float) -> float:
        p = self.p
        ph = 2 * math.pi * motor / p.full_step_mm
        um = p.full_step_amp_um * math.sin(ph) + p.half_step_amp_um * math.sin(2 * ph)
        if p.periodic_amp_um and p.rev_mm:  # once per revolution of the screw / pulley / pinion
            um += p.periodic_amp_um * math.sin(2 * math.pi * motor / p.rev_mm)
        if p.pitch_error_um_per_m:  # cumulative: grows with distance from home (machine 0)
            um += p.pitch_error_um_per_m * motor / 1000.0
        return um

    def _overtravel_um(self, feed: float) -> float:
        tab = self.p.overtravel_um_by_feed
        if not tab:
            return 0.0
        fs, us = zip(*tab)
        if feed <= fs[0]:
            return us[0]
        for (f0, u0), (f1, u1) in zip(tab, tab[1:]):
            if feed <= f1:
                return u0 + (u1 - u0) * (feed - f0) / (f1 - f0)
        return us[-1]

    def move_to(self, motor: float, feed: float, now: float) -> None:
        p = self.p
        if self.t0 is None:
            self.t0 = now
        d = motor - self.motor
        if d == 0:
            return
        s = 1 if d > 0 else -1
        if s != self.last_dir:
            self.trip_len = 0.0
        self.trip_len += abs(d)
        # the carriage trails the motor: half the lost-motion band, plus a lag that grows with
        # how far it has run this way (M5: returns after long trips stop short)
        self.trip = p.trip_A_um * (1 - math.exp(-self.trip_len / p.trip_L_mm))
        # inside the band the carriage stays put until the motor takes up the play: a reversal shorter
        # than the band moves the motor only (a big reversal ends at the far side, as before)
        half = p.lost_motion_um / 2000.0
        self.play = min(max(self.play - d, -half), half)
        self.last_dir = s
        self.motor = motor
        self.over = s * self._overtravel_um(feed)
        self.noise = self.rng.gauss(0.0, p.repeat_sigma_um)

    def carriage(self, now: float) -> float:
        p = self.p
        drift = 0.0 if self.t0 is None else p.drift_um_per_min * (now - self.t0) / 60.0
        um = self._cyclic_um(self.motor) - self.last_dir * self.trip + self.over + self.noise + drift
        return self.motor + self.play + um / 1000.0


# ---------------------------------------------------------------- loop (push-in -> force)
REVERSAL_MM = 0.002  # a push that changes by less is drift and scatter, not the machine turning round


class ForceLoop:
    """Force read at the tool for a push past contact, with toe, hysteresis, creep and
    first-cycle seating. Feed it the push (mm past contact, >= 0) and the time."""

    def __init__(self, lp: Loop) -> None:
        self.lp = lp
        self.peak = 0.0  # push at the last turn-around (mm)
        self.loading = True
        self.turn = 0.0  # furthest push this way (mm): a reversal is a move back from here
        self.seated = False
        self.hold_x = 0.0
        self.hold_t: float | None = None
        self.hold_F = 0.0

    def _envelope(self, x_um: float) -> float:
        """Smooth soft start (parabola over toe_um) joining the straight line k (x - toe/2)."""
        lp = self.lp
        k = lp.stiffness_N_per_mm / 1000.0
        if x_um <= 0:
            return 0.0
        if x_um < lp.toe_um:
            return k * x_um * x_um / (2 * lp.toe_um)
        return k * (x_um - lp.toe_um / 2)

    def force(self, push_mm: float, now: float) -> float:
        lp = self.lp
        x = push_mm * 1000.0
        if self.seated:
            x -= lp.seat_um  # the first load left a permanent set
        if self.loading:
            if push_mm < self.turn - REVERSAL_MM:
                self.loading, self.peak = False, self.turn
                if self.peak * 1000 > lp.seat_um + lp.toe_um:
                    self.seated = True  # takes effect on the next load
                self.turn = push_mm
            else:
                self.turn = max(self.turn, push_mm)
        elif push_mm > self.turn + REVERSAL_MM:
            self.loading, self.turn = True, push_mm
        else:
            self.turn = min(self.turn, push_mm)
        if abs(push_mm - self.hold_x) > REVERSAL_MM:
            self.hold_t, self.hold_x = None, push_mm  # it moved: the creep starts again
        f = self._envelope(x)
        if not self.loading:  # unloading curve sits band_N below, closing at the peak and zero
            xp = self.peak * 1000.0
            frac = max(0.0, min(1.0, x / xp)) if xp > 0 else 0.0
            f = max(0.0, f - lp.band_N * 4 * frac * (1 - frac))
        if self.hold_t is None:
            self.hold_t, self.hold_F = now, f
        dt = now - self.hold_t
        return max(0.0, f - self.hold_F * lp.creep_frac * (1 - math.exp(-dt / lp.creep_tau_s)))
