"""Simulated bench: FakeGrbl + a synthetic dial whose needle follows the fake pin.

Physics (Y-sensing setup): the tip sits in front of the pin; moving the pin -Y
pushes into it. Contact starts at y = Y_CONTACT (minus the pin's sagitta when the
pin is off its crown in X). Needle = free angle + depth x DIV_PER_MM x COSINE, plus
frame noise and an optional backlash on Y. Used by tests and `gserve.py --sim`.

`SimBench(realistic=True)` swaps the instant FakeGrbl for SimGrbl: moves take real time and the
carriage moves like the fitted machine model (models/shapeoko4xl.json), so the dial sees the
machine's lost motion, run lag, overtravel, drift and scatter instead of a perfect axis.
"""
from __future__ import annotations

import math
import random

import cv2
import numpy as np

from camera import FakeFeed
from grbl import FakeGrbl

R_PIN = 3.175
DIV_PER_MM = 1000 / 12.7


class SimBench:
    def __init__(self, y_contact: float = -0.3, cosine: float = 0.84, crown_x: float = 0.1,
                 noise_div: float = 0.05, backlash_mm: float = 0.0, free_deg: float = 170.0,
                 size: int = 720, fps: int = 30, realistic: bool = False, seed: int = 0) -> None:
        if realistic:
            from simgrbl import SimGrbl
            self.grbl = SimGrbl(banner=False, seed=seed)
        else:
            self.grbl = FakeGrbl(banner=False)
        self.y_contact, self.cosine, self.crown_x = y_contact, cosine, crown_x
        self.noise_div, self.backlash, self.free_deg = noise_div, backlash_mm, free_deg
        self.size = size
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
        dx = min(abs(x - self.crown_x), R_PIN * 0.999)
        sag = R_PIN - math.sqrt(R_PIN ** 2 - dx ** 2)
        return max(0.0, (self.y_contact - sag) - self._y_eff)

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
