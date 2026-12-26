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

for_studio also puts two simulated force gauges and a simulated touch probe on the table, so the
stiffness and probe tests run start to finish:

- SimGauge: a push-pull gauge whose tip is a V seat, clamped in front of a pin spot (Y-) and to the
  right of another (X+). The force is the machine model's own measured loop (machine_model.ForceLoop
  with the axis' loop: stiffness, toe, hysteresis, seating, creep, models/shapeoko4xl.json) driven by
  how far the CARRIAGE (lost motion included) is past contact; off the seat the contact comes sooner
  along the flank. The camera shows the gauge's LCD (`aim("gauge")`, which the gauge lock does) drawn
  from the reader's own shipped templates (gaugeread_templates), so gaugeread.GaugeReader reads it
  exactly as it reads the real display: no shortcut around the camera.
- SimProbe: the probe input of the simulated controller (simgrbl.SimGrbl.probe): an aluminium plate
  on a slightly tilted, slightly bowed spoilboard, and a fixed tool-length sensor. The input closes
  when the tool tip (the spindle's Z less the stick-out of the tool in the collet) reaches the plate
  top or the sensor top, with a small trip scatter per touch. Changing the tool (the prompt the
  tool-length test asks) changes the stick-out by what the person measured.
Results from these instruments are saved where every simulator result is (the --sim server's
sim-runs/ folder and its own machine profiles), exactly like the simulated dial's.

Any machine: `SimBench.for_studio(grbl=..., layout=...)` takes the simulated controller and the
instruments' places from a machine profile (simmachine.build: `gserve --sim <machine id>`); with
neither it is the Shapeoko 4 XL bench above, the constants below being its layout
(simmachine.layout reproduces them from the 865 x 456 x 95 travel).
"""
from __future__ import annotations

import math
import random
import re
import threading

import cv2
import numpy as np

from camera import FakeFeed
from grbl import FakeGrbl
from machine_model import ForceLoop, Loop

R_PIN = 3.175
DIV_PER_MM = 1000 / 12.7
PLUNGER_MM = 12.7
Y_TIP = (-30.0, -120.0)  # for_studio: (crown X, tip Y) of the Y- dial (room for the scale test's 60 mm back-off)
X_TIP = (-60.0, -60.0)  # for_studio: (tip X, crown Y) of the X+ dial
# the simulated router's real speed at each dial: the Carbide compact router measured 2026-12-19
# (cam/ladders.SPIN_RPM), so the spindle test finds what it found on the real machine
SPIN_RPM = {1: 10913.0, 2: 13690.0, 3: 18263.0, 4: 24265.0, 5: 28563.0, 6: 31625.0}

# ---- the simulated force gauges (for_studio). Where they are is the simulator's choice (well apart
# from the dials and each other, inside the homed box); how they read is the machine model's loop.
GAUGE_Y = (-150.0, -200.0)  # Y- gauge: (seat X, pin-centre Y at contact on the seat); the pin pushes -Y
GAUGE_X = (-100.0, -260.0)  # X+ gauge: (pin-centre X at contact on the seat, seat Y); the pin pushes +X
GAUGE_START_OFF = (0.05, 0.3)  # where the wizard leaves the pin: (mm off the seat, mm short of contact). Off the seat:
# the real runs placed by eye found the seat 0 to 0.05 mm away (2026-12-18 runs 140926..162603, centering 0-2 rounds)
GAUGE_FLANK = 0.5  # the seat's V: contact comes 0.5 mm sooner per mm off the seat (assumed, ~27 deg)
GAUGE_HALF_W = 4.0  # further off the seat than this the pin misses the tip
GAUGE_REACH = 5.0  # more than this past contact the pin is beside the tip, not on it
GAUGE_REFRESH_S = 0.25  # the LCD shows a new value 4 times a second (assumed; the real display's lag
# measured p90 0.38 s, run 163238, camera included)
GAUGE_PRELOAD_N = 0.2  # gauge force above which the flank's side load holds the side axis against its play (assumed: any firm contact)
GAUGE_NOISE_N = 0.03  # the load cell's own scatter, 1 sigma (assumed)
LCD_SCALE = 0.7  # the display in the camera: 0.7 x the size of the reader's fixture frame (the reader's view fit
# settles exactly at 0.7 and 0.9 from any reading; at 0.75-0.85 it can settle a few % off on a reading of 0.0)
LCD_N_AT = (400.0, 300.0)  # where the display's N label sits in the 720 px picture

# ---- the simulated probe (for_studio): plate on the spoilboard, a fixed tool-length sensor
BED_Z = -85.0  # machine Z of the spoilboard top under the plate's centre (reference tool)
BED_TILT = (0.0005, -0.0003)  # mm per mm along X and Y (assumed; the real plate sat 0.3-0.6 mm off
# flat across a job, prior_art/heightmap.py)
BED_BOW_MM = 0.04  # the spoilboard dips this much more at the plate's centre than at its corners (assumed)
PLATE_BOX = (-600.0, -400.0, -200.0, -100.0)  # x0, y0, x1, y1 machine mm
PLATE_MM = 6.35  # 1/4 in aluminium, wired to the probe input; the clip is on the tool
SENSOR = (-40.0, -420.0, 8.0, -72.0)  # tool-length sensor: centre X, Y, radius, top Z (reference tool)
TRIP_SIGMA_MM = 0.0015  # scatter of the trip per touch (assumed: plate contact + input debounce)


class SimBench:
    def __init__(self, y_contact: float = -0.3, cosine: float = 0.84, crown_x: float = 0.1,
                 noise_div: float = 0.05, backlash_mm: float = 0.0, free_deg: float = 170.0,
                 size: int = 720, fps: int = 30, realistic: bool = False, seed: int = 0,
                 x_contact: float | None = None, crown_y: float = 0.0, in_line_only: bool = False,
                 grbl=None) -> None:
        if grbl is not None:  # a controller built elsewhere (simmachine: from a machine profile)
            self.grbl = grbl
        elif realistic:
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
        self.gauges: list[SimGauge] = []  # for_studio adds the two gauges
        self.probe: SimProbe | None = None  # for_studio wires the probe input
        self.view = "dial"  # what the camera is aimed at: "dial" or "gauge" (aim())
        self.spin_rpm = dict(SPIN_RPM)  # the spindle's real speed at each dial setting
        self.machine = None  # simmachine.spec.SimSpec when built from a profile (None: the Shapeoko bench)
        self.feed = FakeFeed(self.render, fps=fps)
        self._cache: dict[int, np.ndarray] = {}
        self._lcd_cache: dict[str, np.ndarray] = {}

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
    def for_studio(cls, realistic: bool = True, seed: int = 0, grbl=None, layout: dict | None = None) -> "SimBench":
        """The bench `gserve --sim` serves: the Y- dial in front of a pin at X -30, Y -119 (tip at Y -120),
        the X+ dial to the right of a pin at X -61, Y -60 (tip at X -60). Both well inside the box,
        with room for the scale test's 60 mm back-off from a 1 in block. `layout` (simmachine.layout)
        moves every instrument for another machine's bed and travel; `grbl` is its controller."""
        L = default_layout() if layout is None else layout
        yt, xt, gy, gx = L["y_tip"], L["x_tip"], L["gauge_y"], L["gauge_x"]
        b = cls(y_contact=yt[1], crown_x=yt[0], x_contact=xt[0], crown_y=xt[1],
                in_line_only=True, realistic=realistic, seed=seed, grbl=grbl)
        b.gauges = [SimGauge(b, "Y", -1, gy[1], gy[0], seed=seed),
                    SimGauge(b, "X", +1, gx[0], gx[1], seed=seed + 1)]
        b.probe = SimProbe(b, seed=seed, plate_box=tuple(L["plate_box"]), sensor=tuple(L["sensor"]),
                           bed_z=L["bed_z"])
        if hasattr(b.grbl, "probe"):
            b.grbl.probe = b.probe
        return b

    def tool_pos(self) -> tuple[float, float, float]:
        """Where the tool really is (machine mm): the carriage on the realistic machine."""
        if hasattr(self.grbl, "carriage"):
            return self.grbl.carriage("X"), self.grbl.carriage("Y"), self.grbl.carriage("Z")
        x, y, z = self.grbl.pos
        return x, y, z

    def aim(self, view: str) -> None:
        """The simulated person points the camera at the dial or at the gauge's display (the dial
        and gauge locks do this on the simulator, as the person does when a page asks)."""
        if view in ("dial", "gauge") and (view == "dial" or self.gauges):
            self.view = view

    def hint(self) -> dict:
        """Where the simulated instruments are, for the wizard's setup steps."""
        from suites import BLOCK_SHORT_IN
        blk = BLOCK_SHORT_IN * 25.4 + 2.0  # the pin ~2 mm from the block's 1 in side (scale tests)
        out = {"dial_y": {"tip": [self.crown_x, self.y_contact], "pin": [self.crown_x, self.y_contact + 1.0],
                          "pin_block": [self.crown_x, round(self.y_contact + blk, 1)]},
               "dial_x": None if self.x_contact is None else
               {"tip": [self.x_contact, self.crown_y], "pin": [self.x_contact - 1.0, self.crown_y],
                "pin_block": [round(self.x_contact - blk, 1), self.crown_y]}}
        for g in self.gauges:
            out[f"gauge_{g.axis.lower()}"] = g.hint()
        if self.probe is not None:
            out.update(self.probe.hint())
        return out

    # ---- the simulated person (gserve's App.answer calls this as Continue is pressed)
    def operator(self, text: str, value: float | None = None) -> None:
        """Do what a test's prompt asks, as a person at the machine would, before it goes on
        (value: what they typed into the prompt, if it asked for a number)."""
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
        if self.probe is not None and value is not None and re.search(r"Change to tool", t):
            self.probe.tool_extra_mm = float(value)  # the new tool sticks out by what the person measured

    def reset_person(self) -> None:
        """A new run starts with the bench as the setup steps leave it: router off, no block, no taps,
        the reference tool in the collet, the camera back on the dial (a gauge test aims it at the gauge's display)."""
        self.block, self.spindle_dial, self.tapping = {"X": 0.0, "Y": 0.0}, None, None
        self.view = "dial"
        if self.probe is not None:
            self.probe.tool_extra_mm = 0.0

    def audio_context(self) -> dict:
        """What simaudio needs from the simulated person: the router (rpm at its dial) and the taps."""
        rpm = self.spin_rpm.get(self.spindle_dial) if self.spindle_dial else None
        return {"spindle_rpm": rpm, "tapping": self.tapping}

    def needle_deg(self) -> float:
        div = self.depth_mm() * DIV_PER_MM * self.cosine + random.gauss(0, self.noise_div)
        return (self.free_deg + div * 6.0) % 360

    def render(self) -> np.ndarray:
        for g in self.gauges:  # the gauges feel the pin whether or not the camera looks at them
            g.update()
        if self.view == "gauge" and self.gauges:
            return self._lcd(min(self.gauges, key=lambda g: g.distance()).shown)
        a = self.needle_deg()
        key = int(round(a * 20))  # 0.05 deg cache bins
        img = self._cache.get(key)
        if img is None:
            img = _dial(key / 20.0, self.size)
            if len(self._cache) < 4000:
                self._cache[key] = img
        return img


    def _lcd(self, value: float) -> np.ndarray:
        txt = f"{value:.1f}"
        img = self._lcd_cache.get(txt)
        if img is None:
            img = lcd_frame(value, self.size)
            if len(self._lcd_cache) < 2000:
                self._lcd_cache[txt] = img
        return img


class SimGauge:
    """One push-pull force gauge on the table (see the module docstring). `axis`/`toward`: the pin
    moves along axis in direction toward into it; `contact`: the pin centre's coordinate on that
    axis at contact on the seat; `seat`: the seat's coordinate on the other horizontal axis."""

    def __init__(self, bench: SimBench, axis: str, toward: int, contact: float, seat: float, seed: int = 0) -> None:
        self.bench, self.axis, self.toward, self.contact, self.seat = bench, axis, toward, contact, seat
        self.side = "X" if axis == "Y" else "Y"
        params = getattr(bench.grbl, "params", None)
        self.loop = ForceLoop(params.axis(axis).loop if params is not None else Loop())
        self.rng = random.Random(1000 + seed)
        self.force_n, self.shown, self._t_shown = 0.0, 0.0, -1e9
        self._lock = threading.Lock()

    def push_mm(self, pos: dict[str, float] | None = None) -> float:
        """How far the pin is past contact (mm, >= 0): on the seat's flank contact comes sooner."""
        if pos is None:
            x, y, z = self.bench.tool_pos()
            pos = {"X": x, "Y": y, "Z": z}
        off = abs(pos[self.side] - self.seat)
        if off >= GAUGE_HALF_W:
            return 0.0
        push = self.toward * (pos[self.axis] - self.contact) + GAUGE_FLANK * off
        return 0.0 if push <= 0 or push > GAUGE_REACH else push

    def distance(self) -> float:
        x, y, _ = self.bench.tool_pos()
        p = {"X": x, "Y": y}
        return math.hypot(p[self.axis] - self.contact, p[self.side] - self.seat)

    def update(self, now: float | None = None) -> float:
        """Advance the loop to now; the LCD takes a new value every GAUGE_REFRESH_S."""
        import time as _t
        now = _t.monotonic() if now is None else now
        with self._lock:
            # while a move runs SimGrbl.carriage() reports the motor (no lost motion): the loop is
            # advanced only between moves, so its loading / unloading state sees where the tool stops
            if not getattr(self.bench.grbl, "blocks", None):
                self._preload()
                self.force_n = self.loop.force(self.push_mm(), now)
            if now - self._t_shown >= GAUGE_REFRESH_S:
                self._t_shown = now
                self.shown = max(0.0, round(self.force_n + self.rng.gauss(0.0, GAUGE_NOISE_N), 1))
        return self.force_n

    def _preload(self) -> None:
        """While the gauge pushes back on the pin, the load takes up the play: the gauge's reaction holds
        the push axis' carriage against the face of the drive that pushes it in (so backing off moves the
        carriage at once until the load is gone), and the seat's V pushes the pin sideways toward its
        bottom, which slides the side axis' carriage inside its lost-motion band as close to the seat as
        the band allows. Unloaded, the play is left where it is."""
        drives = getattr(self.bench.grbl, "drives", {})
        if self.force_n < GAUGE_PRELOAD_N:
            return
        push = drives.get(self.axis)
        if push is not None:
            push.play = -self.toward * push.p.lost_motion_um / 2000.0
        drive = drives.get(self.side)
        if drive is None:
            return
        x, y, _ = self.bench.tool_pos()
        off = (x if self.side == "X" else y) - self.seat
        if abs(off) >= GAUGE_HALF_W:
            return
        half = drive.p.lost_motion_um / 2000.0
        drive.play = min(max(drive.play - off, -half), half)

    def hint(self) -> dict:
        """For the wizard: the seat (contact point) and where to leave the pin (just short of it)."""
        off, short = GAUGE_START_OFF
        if self.axis == "Y":
            tip = [self.seat, self.contact]
            pin = [round(self.seat + off, 3), round(self.contact - self.toward * short, 3)]
        else:
            tip = [self.contact, self.seat]
            pin = [round(self.contact - self.toward * short, 3), round(self.seat + off, 3)]
        return {"tip": tip, "pin": pin}


class SimProbe:
    """The simulated controller's probe input (see the module docstring)."""

    def __init__(self, bench: SimBench, seed: int = 0, plate_box: tuple = PLATE_BOX, sensor: tuple = SENSOR,
                 bed_z: float = BED_Z) -> None:
        self.bench = bench
        self.tool_extra_mm = 0.0  # stick-out of the tool in the collet beyond the reference tool
        # a tool changer's tool: how much longer than the reference tool the tool in the spindle is
        # (simmachine.tooling sets it at each change; the person's manual change is tool_extra_mm)
        self.tool_offset_mm = 0.0
        self.plate_box, self.sensor, self.bed_top = tuple(plate_box), tuple(sensor), float(bed_z)
        self.rng = random.Random(2000 + seed)
        self._jitter = 0.0

    def bed_z(self, x: float, y: float) -> float:
        x0, y0, x1, y1 = self.plate_box
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        u, v = (x - cx) / ((x1 - x0) / 2), (y - cy) / ((y1 - y0) / 2)  # -1..1 across the plate
        return self.bed_top + BED_TILT[0] * (x - cx) + BED_TILT[1] * (y - cy) - BED_BOW_MM * (1 - 0.5 * (u * u + v * v))

    def surface_z(self, x: float, y: float) -> float | None:
        """Machine Z of what the probe input is wired to under (x, y) for the reference tool, or None."""
        x0, y0, x1, y1 = self.plate_box
        if x0 <= x <= x1 and y0 <= y <= y1:
            return self.bed_z(x, y) + PLATE_MM
        sx, sy, r, top = self.sensor
        if math.hypot(x - sx, y - sy) <= r:
            return top
        return None

    def begin(self) -> None:
        """A probe cycle starts: this touch's trip scatter."""
        self._jitter = self.rng.gauss(0.0, TRIP_SIGMA_MM)

    def contact(self, x: float, y: float, z: float) -> bool:
        s = self.surface_z(x, y)
        return s is not None and z - self.tool_extra_mm - self.tool_offset_mm <= s + self._jitter

    def hint(self) -> dict:
        x0, y0, x1, y1 = self.plate_box
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        return {"plate": {"box": list(self.plate_box), "at": [cx, cy], "top_z": round(self.bed_z(cx, cy) + PLATE_MM, 3)},
                "sensor": {"at": [self.sensor[0], self.sensor[1]], "top_z": self.sensor[3]}}


def default_layout() -> dict:
    """The Shapeoko 4 XL bench's instrument places (the constants above), in simmachine.layout's form."""
    return {"y_tip": Y_TIP, "x_tip": X_TIP, "gauge_y": GAUGE_Y, "gauge_x": GAUGE_X,
            "plate_box": PLATE_BOX, "sensor": SENSOR, "bed_z": BED_Z}


def lcd_frame(value: float, size: int = 720, s: float = LCD_SCALE, n_at: tuple[float, float] = LCD_N_AT,
              face: int = 150, dark: int = 60) -> np.ndarray:
    """The force gauge's LCD as the camera sees it, showing `value` N, drawn from the reader's own
    templates (gaugeread_templates: the N label, the digit glyphs harvested from the real display, the
    up arrow for a reading below zero) at the reader's geometry, on an even face with the window's
    left and bottom border. The decimal point and segment d are behind the bezel from this camera, as
    on the real one."""
    import gaugeread as G
    img = np.full((size, size), 70, np.float32)  # the gauge body around the window
    nx, ny = n_at
    X = lambda u: nx + s * u  # noqa: E731
    Y = lambda v: ny + s * v  # noqa: E731
    img[int(Y(-60)):int(Y(185)), int(X(-425)):int(X(330))] = face
    cv2.rectangle(img, (int(X(-425)), int(Y(-60))), (int(X(-417)), int(Y(185))), 35, -1)  # left border
    cv2.rectangle(img, (int(X(-425)), int(Y(150))), (int(X(330)), int(Y(156))), 35, -1)  # bottom border
    t = cv2.imread(str(G.FIXTURE), cv2.IMREAD_GRAYSCALE).astype(np.float32)
    t = cv2.resize(t, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    t = t - t.max() + face
    h, w = t.shape
    ya, xa = int(round(ny - h / 2)), int(round(nx - w / 2))
    img[ya:ya + h, xa:xa + w] = t
    digits = f"{abs(value):.1f}".replace(".", "")
    gl, up = G.glyphs(), s / G.K
    for k, ch in zip((1, 0, -1, -2), reversed(digits)):
        g = cv2.resize(gl[ch], None, fx=up, fy=up, interpolation=cv2.INTER_LINEAR)
        xa, ya = int(round(X(G.ONES_U + k * G.PITCH - G.CELL_HALF_U))), int(round(Y(G.CELL_V[0])))
        img[ya:ya + g.shape[0], xa:xa + g.shape[1]] -= dark * np.clip(g, 0, None)
    if value < 0:  # the gauge has no minus sign: the up arrow left of the digits is lit
        a = cv2.resize(G._arrow_tpl(), None, fx=up, fy=up, interpolation=cv2.INTER_LINEAR)
        xa, ya = int(round(X(-340))), int(round(Y(40)))
        img[ya:ya + a.shape[0], xa:xa + a.shape[1]] -= dark * np.clip(a, 0, None)
    out = np.clip(img, 0, 255).astype(np.uint8)
    cv2.putText(out, "SIMULATED GAUGE", (int(X(-380)), int(Y(250))), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 200, 2)
    return out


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
