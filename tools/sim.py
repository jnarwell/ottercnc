"""Simulated bench: FakeGrbl + a synthetic dial whose needle follows the fake pin.

Physics (Y-sensing setup): the tip sits in front of the pin; moving the pin -Y
pushes into it. Contact starts at y = Y_CONTACT (minus the pin's sagitta when the
pin is off its crown in X). Needle = free angle + depth x DIV_PER_MM x COSINE, plus
frame noise and an optional backlash on Y. Used by tests and `gserve.py --sim`.

`SimBench(realistic=True)` swaps the instant FakeGrbl for SimGrbl: moves take real time and the
carriage moves like the fitted machine model (models/shapeoko4xl.json), so the dial sees the
machine's lost motion, run lag, overtravel, drift and scatter instead of a perfect axis.

`gserve --sim` builds the bench with `SimBench.for_studio()`: both dials inside the homed box
(the sim homes to MPos -3, the box ends at -1), a second dial for the X+ setup, contact only when
the pin is in line with a tip, and `operator(prompt_text)`: what the simulated person does when
they press Continue on a test's prompt (router dial on / off, a 1-2-3 block between pin and tip,
tapping the bit). simaudio hears the router and the taps through `audio_context()`.
"""
from __future__ import annotations

import math
import random
import re

import cv2
import numpy as np

from camera import FakeFeed
from grbl import FakeGrbl

R_PIN = 3.175
DIV_PER_MM = 1000 / 12.7
PLUNGER_MM = 12.7
Y_TIP = (-30.0, -120.0)  # for_studio: (crown X, tip Y) of the Y- dial (room for the scale test's 60 mm back-off)
X_TIP = (-60.0, -60.0)  # for_studio: (tip X, crown Y) of the X+ dial
# the simulated router's real speed at each dial: the Carbide compact router measured 2026-12-19
# (cam/ladders.SPIN_RPM), so the spindle test finds what it found on the real machine
SPIN_RPM = {1: 10913.0, 2: 13690.0, 3: 18263.0, 4: 24265.0, 5: 28563.0, 6: 31625.0}


class SimBench:
    def __init__(self, y_contact: float = -0.3, cosine: float = 0.84, crown_x: float = 0.1,
                 noise_div: float = 0.05, backlash_mm: float = 0.0, free_deg: float = 170.0,
                 size: int = 720, fps: int = 30, realistic: bool = False, seed: int = 0,
                 x_contact: float | None = None, crown_y: float = 0.0, in_line_only: bool = False) -> None:
        if realistic:
            from simgrbl import SimGrbl
            self.grbl = SimGrbl(banner=False, seed=seed)
        else:
            self.grbl = FakeGrbl(banner=False)
        self.y_contact, self.cosine, self.crown_x = y_contact, cosine, crown_x
        self.noise_div, self.backlash, self.free_deg = noise_div, backlash_mm, free_deg
        self.size = size
        self.x_contact, self.crown_y, self.in_line_only = x_contact, crown_y, in_line_only
        self.block = {"X": 0.0, "Y": 0.0}  # a 1-2-3 block between pin and tip (mm along that axis)
        self.spindle_dial: int | None = None  # the simulated router, switched on by operator()
        self.tapping: str | None = None  # "bit" / "body" while the simulated person taps
        self._y_eff, self._last_y = 0.0, 0.0
        self.feed = FakeFeed(self.render, fps=fps)
        self._cache: dict[int, np.ndarray] = {}

    def depth_mm(self) -> float:
        if hasattr(self.grbl, "carriage"):
            x, y = self.grbl.carriage("X"), self.grbl.carriage("Y")
        else:
            x, y, _ = self.grbl.pos
        dy = y - self._last_y  # backlash: Y output lags reversals by `backlash`
        self._last_y = y
        self._y_eff = min(max(self._y_eff + dy, y - self.backlash / 2), y + self.backlash / 2) \
            if self.backlash else y
        dx = abs(x - self.crown_x)
        if self.in_line_only and dx >= R_PIN:
            dy_depth = 0.0
        else:
            dx = min(dx, R_PIN * 0.999)
            sag = R_PIN - math.sqrt(R_PIN ** 2 - dx ** 2)
            dy_depth = self._reach(max(0.0, (self.y_contact + self.block["Y"] - sag) - self._y_eff))
        if self.x_contact is None:
            return self._travel(dy_depth)
        dy = abs(y - self.crown_y)
        if dy >= R_PIN:
            return self._travel(dy_depth)
        sag = R_PIN - math.sqrt(R_PIN ** 2 - min(dy, R_PIN * 0.999) ** 2)
        return self._travel(dy_depth + self._reach(max(0.0, x - (self.x_contact - self.block["X"] + sag))))

    def _reach(self, depth: float) -> float:
        """in_line_only: a pin far past a tip is beside the dial, not pushing it (no contact)."""
        return 0.0 if self.in_line_only and depth > PLUNGER_MM + 2.0 else depth

    def _travel(self, depth: float) -> float:
        """A plunger has 12.7 mm of travel; the studio bench never shows more."""
        return min(depth, PLUNGER_MM) if self.in_line_only else depth

    @classmethod
    def for_studio(cls, realistic: bool = True, seed: int = 0) -> "SimBench":
        """The bench `gserve --sim` serves: the Y- dial in front of a pin at X -30, Y -119 (tip at Y -120),
        the X+ dial to the right of a pin at X -61, Y -60 (tip at X -60). Both well inside the box,
        with room for the scale test's 60 mm back-off from a 1 in block."""
        return cls(y_contact=Y_TIP[1], crown_x=Y_TIP[0], x_contact=X_TIP[0], crown_y=X_TIP[1],
                   in_line_only=True, realistic=realistic, seed=seed)

    def hint(self) -> dict:
        """Where the simulated instruments are, for the wizard's setup steps."""
        from suites import BLOCK_SHORT_IN
        blk = BLOCK_SHORT_IN * 25.4 + 2.0  # the pin ~2 mm from the block's 1 in side (scale tests)
        return {"dial_y": {"tip": [self.crown_x, self.y_contact], "pin": [self.crown_x, self.y_contact + 1.0],
                           "pin_block": [self.crown_x, round(self.y_contact + blk, 1)]},
                "dial_x": None if self.x_contact is None else
                {"tip": [self.x_contact, self.crown_y], "pin": [self.x_contact - 1.0, self.crown_y],
                 "pin_block": [round(self.x_contact - blk, 1), self.crown_y]}}

    # ---- the simulated person (gserve's App.answer calls this as Continue is pressed)
    def operator(self, text: str) -> None:
        """Do what a test's prompt asks, as a person at the machine would, before it goes on."""
        t = " ".join(str(text).split())
        m = re.search(r"router dial to (\d)\b.*switch it ON", t, re.I)
        if m:
            self.spindle_dial = int(m.group(1))
        elif re.search(r"router OFF|switch the router off", t, re.I):
            self.spindle_dial = None
        self.tapping = "bit" if re.search(r"tap the SIDE of the bit", t) else \
            "body" if re.search(r"tap the router BODY", t) else None
        m = re.search(r"1-2-3 block .*?its ([\d.]+) in side along ([XY])", t)
        if m:
            self.block = {"X": 0.0, "Y": 0.0, m.group(2): float(m.group(1)) * 25.4}
        m = re.search(r"Turn the block so its ([\d.]+) in side runs along ([XY])", t)
        if m:
            self.block = {"X": 0.0, "Y": 0.0, m.group(2): float(m.group(1)) * 25.4}

    def reset_person(self) -> None:
        """A new run starts with the bench as the setup steps leave it: router off, no block, no taps."""
        self.block, self.spindle_dial, self.tapping = {"X": 0.0, "Y": 0.0}, None, None

    def audio_context(self) -> dict:
        """What simaudio needs from the simulated person: the router (rpm at its dial) and the taps."""
        rpm = SPIN_RPM.get(self.spindle_dial) if self.spindle_dial else None
        return {"spindle_rpm": rpm, "tapping": self.tapping}

    def needle_deg(self) -> float:
        div = self.depth_mm() * DIV_PER_MM * self.cosine + random.gauss(0, self.noise_div)
        return (self.free_deg + div * 6.0) % 360

    def render(self) -> np.ndarray:
        a = self.needle_deg()
        key = int(round(a * 20))  # 0.05 deg cache bins
        img = self._cache.get(key)
        if img is None:
            img = _dial(key / 20.0, self.size)
            if len(self._cache) < 4000:
                self._cache[key] = img
        return img


def _dial(angle: float, size: int) -> np.ndarray:
    c, r = (size // 2, size // 2), int(size * 0.36)
    img = np.full((size, size), 90, np.uint8)
    cv2.circle(img, c, r, 245, -1)
    cv2.circle(img, c, r, 20, 10)
    for k in range(60):
        t = math.radians(k * 6)
        cv2.line(img, (int(c[0] + 0.88 * r * math.sin(t)), int(c[1] - 0.88 * r * math.cos(t))),
                 (int(c[0] + 0.97 * r * math.sin(t)), int(c[1] - 0.97 * r * math.cos(t))), 30, 2)
    t = math.radians(angle)
    cv2.line(img, (int(c[0] - 0.12 * r * math.sin(t)), int(c[1] + 0.12 * r * math.cos(t))),
             (int(c[0] + 0.8 * r * math.sin(t)), int(c[1] - 0.8 * r * math.cos(t))), 15, 4)
    cv2.circle(img, c, 12, 15, -1)
    return img
