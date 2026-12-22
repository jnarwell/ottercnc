"""Synthetic microphone for `gserve --sim`: a router that is louder and broadband when the
simulated tool is below the stock top, and chatters when it is pushed too hard.

context() -> {"mpos": (x, y, z) or None, "t": that status's time, "zero_z": stock-top machine Z or None, "spindle": bool}
is read every block. The model (made up, tuned so the governor can be exercised end to end):
  spindle   rpm (dial 1 = 10,000), sagging SAG_PER_MM per mm of depth; runout line at 1x and
            tooth-pass harmonics (flutes x) with 1/k amplitudes, while spindle is True
  contact   depth = zero_z - z > 0: broadband noise ~ sqrt(depth) * sqrt(speed / REF_SPEED)
  chatter   load = depth * speed (mm * mm/min) over CHATTER_LOAD: a tone at CHATTER_HZ (between
            spindle harmonics) growing with the excess load. Lowering the feed override lowers
            the speed, the load and the chatter: the loop the governor closes.
  person    context "spindle_rpm" (the simulated person switched the router on at a dial for a
            sound test: sim.SimBench.operator) runs the spindle at that speed with no job; context
            "tapping" ("bit" / "body") rings the bit or the router body every TAP_EVERY_S, a decaying
            mode set (TAP_MODES) as a screwdriver handle does.
Speed comes from successive MPos (the simulator's status reports carry no FS feed).
"""
from __future__ import annotations

import math
import threading
import time
from typing import Callable

import numpy as np

from audio import BLOCK, FS, AudioFeed

ROOM = 0.002
RUNOUT = 0.02
TOOTH = 0.05
N_TOOTH_HARM = 12
REF_SPEED = 500.0  # mm/min
CONTACT = 0.03
MOTION = 0.002
CHATTER_HZ = 3070.0  # between spindle harmonics 18 and 19 (also with the sag under load)
CHATTER_LOAD = 450.0  # depth mm * mm/min: 0.5 mm at 900 mm/min
CHATTER_AMP = 0.05
SAG_PER_MM = 0.03
TAP_EVERY_S = 2.0
TAP_TAU_S = 0.06
TAP_MODES = {"bit": ((3070.0, 0.35), (5480.0, 0.15)), "body": ((1240.0, 0.30), (3070.0, 0.10))}


class SimAudio(AudioFeed):
    def __init__(self, context: Callable[[], dict], rpm: float = 10_000.0, flutes: int = 2, seed: int = 0,
                 chatter_load: float = CHATTER_LOAD, **kw) -> None:
        super().__init__(flutes=flutes, label="simulated router microphone", **kw)
        self.context, self.rpm, self.sim_flutes, self.chatter_load = context, rpm, flutes, chatter_load
        self.rng = np.random.default_rng(seed)
        self._src: threading.Thread | None = None
        self._phase = np.zeros(N_TOOTH_HARM + 2)
        self._chat_phase = 0.0
        self._last: tuple[float, tuple] | None = None
        self.speed = 0.0  # mm/min, smoothed
        self.state = {"depth": 0.0, "speed": 0.0, "load": 0.0, "chatter": 0.0}
        self._tap_t: float | None = None  # stream time of the last tap
        self._tap_n = 0  # samples made so far (the tap clock)

    @property
    def running(self) -> bool:
        return self._src is not None and self._src.is_alive()

    def _start_source(self) -> None:
        if self.running:
            return
        self._src = threading.Thread(target=self._loop, daemon=True)
        self._src.start()

    def _stop_source(self) -> None:
        self._stop.set()
        if self._src is not None:
            self._src.join(timeout=2)

    def _loop(self) -> None:
        next_t = time.time()
        while not self._stop.is_set():
            next_t += BLOCK / FS
            self.publish(self.block(time.time()), time.time())
            d = next_t - time.time()
            if d > 0:
                time.sleep(d)
            elif d < -0.5:  # the host stalled: do not try to catch up a backlog
                next_t = time.time()

    def _update_speed(self, now: float, mpos, t_status: float | None) -> None:
        """Speed between successive status reports (their own timestamps, not ours)."""
        if mpos is None:
            self.speed = 0.0
            return
        t = now if t_status is None else t_status
        if self._last is None:
            self._last = (t, tuple(mpos))
            return
        t0, p0 = self._last
        if t - t0 >= 0.05:
            v = math.dist(mpos, p0) / (t - t0) * 60.0
            self.speed += 0.5 * (v - self.speed)
            self._last = (t, tuple(mpos))
        elif now - t0 > 0.5:  # no new report for a while: not moving as far as we know
            self.speed = 0.0

    def block(self, now: float) -> np.ndarray:
        ctx = self.context() or {}
        mpos, zero_z = ctx.get("mpos"), ctx.get("zero_z")
        self._update_speed(now, mpos, ctx.get("t"))
        depth = max(0.0, zero_z - mpos[2]) if mpos is not None and zero_z is not None else 0.0
        moving = self.speed > 1.0
        load = depth * self.speed if moving else 0.0
        n = BLOCK
        x = ROOM * self.rng.standard_normal(n)
        if moving:
            x += MOTION * min(2.0, self.speed / REF_SPEED) * self.rng.standard_normal(n)
        x += self._taps(now, ctx.get("tapping"), n)
        if ctx.get("spindle") or ctx.get("spindle_rpm"):
            f_sp = float(ctx.get("spindle_rpm") or self.rpm) / 60.0 * (1.0 - SAG_PER_MM * min(depth, 3.0))
            t = np.arange(1, n + 1) / FS
            freqs = [f_sp] + [k * self.sim_flutes * f_sp for k in range(1, N_TOOTH_HARM + 1)]
            amps = [RUNOUT] + [TOOTH / k for k in range(1, N_TOOTH_HARM + 1)]
            for i, (f, a) in enumerate(zip(freqs, amps)):
                if f < FS / 2:
                    x += a * np.sin(self._phase[i] + 2 * np.pi * f * t)
                    self._phase[i] = (self._phase[i] + 2 * np.pi * f * n / FS) % (2 * np.pi)
            if depth > 0 and moving:
                x += CONTACT * math.sqrt(min(depth, 3.0) / 0.5) * math.sqrt(min(self.speed, 3000) / REF_SPEED) \
                    * self.rng.standard_normal(n)
            excess = load / self.chatter_load - 1.0 if self.chatter_load > 0 else -1.0
            chat = CHATTER_AMP * min(1.0, max(0.0, excess) * 4.0)
            if chat > 0:
                x += chat * np.sin(self._chat_phase + 2 * np.pi * CHATTER_HZ * t)
            self._chat_phase = (self._chat_phase + 2 * np.pi * CHATTER_HZ * n / FS) % (2 * np.pi)
        else:
            chat = 0.0
        self.state = {"depth": round(depth, 3), "speed": round(self.speed, 1), "load": round(load, 1),
                      "chatter": round(chat, 4)}
        return (np.clip(x, -1, 1) * 32767).astype(np.int16)

    def _taps(self, now: float, what: str | None, n: int) -> np.ndarray:
        """A tap every TAP_EVERY_S while the simulated person taps: each mode rings and decays."""
        out = np.zeros(n)
        t_start = self._tap_n / FS  # the stream's own sample clock: wall-clock jitter would break the ringing's phase
        self._tap_n += n
        t_end = self._tap_n / FS
        if not what:
            self._tap_t = None
            return out
        if self._tap_t is None:
            self._tap_t = t_start + 0.5 - TAP_EVERY_S  # the first tap half a second in
        k = self._tap_t
        while k + TAP_EVERY_S <= t_end:
            k += TAP_EVERY_S
            self._tap_t = k
        ts = t_start + np.arange(n) / FS
        for t0 in (self._tap_t - TAP_EVERY_S, self._tap_t):  # this tap and the one still ringing
            dt = ts - t0
            on = dt >= 0
            for f, a in TAP_MODES[what]:
                out[on] += a * np.exp(-dt[on] / TAP_TAU_S) * np.sin(2 * np.pi * f * dt[on])
        return out

    def health(self) -> dict:
        return {**super().health(), "sim": dict(self.state)}
