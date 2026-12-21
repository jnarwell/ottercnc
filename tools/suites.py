"""The preprogrammed test library.

Order of business:
  1. CALIBRATE the measurement chain (camera + reader + indicator) - what can we
     trust, how noisy, how fast does it settle, what is one division really worth.
  2. MACHINE tests on one axis, all starting from the same touch-off (P0).
  3. FORCE tests (hand-applied with the force gauge) once 1 and 2 are in.

Every contact test starts with TouchOff(): back off, confirm the needle is at rest,
approach in single microsteps until the needle moves, preload, call that P0.
"""
from __future__ import annotations

from dataclasses import replace

from newtests import new_suites
import math

from program import (Capture, Fence, Hold, Listen, Move, Path, Prompt, Read, Test, TickCal, TouchOff,
                     TouchSpec, away, into)

TY = TouchSpec()  # current setup: indicator tip in front of the pin, senses Y, pin moves -Y into it
TX_PLUS = TouchSpec(axis="X", toward=+1)  # indicator to the RIGHT of the pin: pin moves +X into it
TX_MINUS = TouchSpec(axis="X", toward=-1)  # indicator to the LEFT of the pin: pin moves -X into it

SHIM_MIN_MM, SHIM_MAX_MM = 0.03, 0.25  # 0.25 mm = ~20 div: stays inside the over-range guard
BLOCK_SHORT_IN, BLOCK_LONG_IN = 1.0, 3.0  # 1-2-3 block, turned from its 1 in side to its 3 in side


def _lateral(t: TouchSpec) -> str:
    return "X" if t.axis == "Y" else "Y"


# ---- 1. calibration of the measurement chain -----------------------------------------
def cal_free_noise(t: TouchSpec = TY, seconds: float = 30) -> Test:
    return Test(
        "C0-free-noise", "Camera + reader noise, tip free",
        "Needle at rest, nothing touching: any change is camera/reader noise or drift "
        "(autofocus, exposure, vibration of the phone).",
        "Indicator in view; pin may be anywhere in front of it", "noise",
        (Move(t.axis, -t.toward * 0.6, 60), Hold("free", seconds, 0)),
        fence=Fence(max_out_mm=0.7))


def cal_dial_scale() -> Test:
    return Test(
        "C1-dial-scale", "Dial scale from its own graduations",
        "Finds the 60 printed graduations in the tilt-corrected face. Even spacing proves "
        "the tilt correction; the residual is the reader's angle error in divisions.",
        "Needle at rest, face fully visible", "ticks", (TickCal(),), contact=False)


def cal_contact_noise(t: TouchSpec = TY, seconds: float = 60) -> Test:
    return Test(
        "C2-contact-noise", "Noise at P0, tip loaded, motors holding",
        "Same as C0 but in contact: adds machine vibration and holding-current jitter.",
        "Indicator tip in front of the pin", "noise",
        (TouchOff(), Hold("P0", seconds, 0)))


def cal_step_response(t: TouchSpec = TY) -> Test:
    steps: list = [TouchOff(), Capture("steps", True)]
    for feed in (30, 300):
        for _ in range(3):
            steps += [into(t, 0.1, feed), Hold(f"in F{feed}", 1.5, 0),
                      away(t, 0.1, feed), Hold(f"out F{feed}", 1.5, 0)]
    steps.append(Capture("steps", False))
    return Test(
        "C3-step-response", "How long until a reading is settled",
        "0.1 mm steps recorded on every frame: camera latency + needle/machine settling. "
        "Sets the settle time used by every later reading.",
        "Indicator tip in front of the pin", "step_response", tuple(steps))


def cal_reader_vs_eye(t: TouchSpec = TY) -> Test:
    steps: list = [TouchOff()]
    for k, depth in enumerate((0.0, 0.05, 0.10, 0.0)):
        if k:
            steps.append(into(t, depth - prev, 10))
        steps += [Read(f"depth {depth:.2f}"),
                  Prompt("Read the dial by eye and type the number of divisions you see "
                         "(clockwise from 0 positive, e.g. 7.5).", "eye_div", "div")]
        prev = depth
    return Test(
        "C4-reader-vs-eye", "Reader against your eye",
        "At four positions you read the dial and type it in. Compares the camera reader "
        "with a person (change between positions, so zero offsets drop out).",
        "Indicator tip in front of the pin; you can see the dial", "reader_vs_eye", tuple(steps))


def cal_gain_crown(t: TouchSpec = TY, half_mm: float = 0.9, step: float = 0.1) -> Test:
    lat = _lateral(t)
    n = int(round(half_mm / step))
    steps: list = [TouchOff(), Read("x 0")]
    for k in range(1, n + 1):  # out to -half
        steps += [Move(lat, -step, 30), Read(f"{lat} {-k * step:+.2f}")]
    for k in range(-n + 1, n + 1):  # across to +half
        steps += [Move(lat, step, 30), Read(f"{lat} {k * step:+.2f}")]
    for k in range(n - 1, -1, -1):  # back to 0
        steps += [Move(lat, -step, 30), Read(f"{lat} {k * step:+.2f}")]
    return Test(
        "C5-gain-crown", "What one division is really worth (pin crown sweep)",
        f"Sweeps the pin sideways ({lat}) under the tip. The surface falls away as a circle "
        "of the pin's radius, so the reading curve gives the indicator's real gain "
        "(cosine error included) and where the crown is. Uses the pin diameter "
        "(0.2500 in nominal - check with the micrometer).",
        "1/4 in pin in the collet, tip on the pin's front face", "crown",
        tuple(steps), touch=TouchSpec(preload_div=25.0),
        fence=Fence(max_in_mm=0.05, max_lateral_mm=half_mm + 0.01))


def _dir(t: TouchSpec, sign: int) -> str:
    return f"{t.axis}{'+' if t.toward * sign > 0 else '-'}"


def gain_shim(t: TouchSpec = TY, reps: int = 3, gap: float = 1.0) -> Test:
    """Gain of the whole chain (indicator + stylus angle + reader) from a shim measured with
    the micrometer: the machine only has to come back to the same place (about 1 um)."""
    t = replace(t, preload_div=10.0)  # more room for the shim inside the dial's travel
    back = [into(t, gap - 0.4, 60)] + [into(t, 0.05, 30) for _ in range(8)]  # guard after every 0.05
    steps: list = [Prompt(f"Measure the shim with the micrometer and type its thickness in mm "
                          f"({SHIM_MIN_MM}-{SHIM_MAX_MM} mm, e.g. a 0.004 in feeler blade = 0.10). "
                          "Thin, flat and stiff: feeler blade or shim stock, not paper.",
                          "shim_mm", "mm", SHIM_MIN_MM, SHIM_MAX_MM),
                   TouchOff(), Read("bare 0")]
    for k in range(reps):
        steps += [away(t, gap, 60),
                  Prompt("Slide the shim between the indicator tip and the pin, flat on the pin's "
                         "face. Hold it loosely by its end (don't push). Hand out of the camera "
                         "view, then Continue."),
                  *back, Read(f"shim {k}"), away(t, gap, 60),
                  Prompt("Take the shim out. Hand out of the camera view, then Continue."),
                  *back, Read(f"bare {k + 1}")]
    return Test(
        "G1-gain-shim", "What one division is really worth (shim)",
        f"Back off {gap:g} mm, put a micrometer-measured shim between tip and pin, come back "
        f"to the same place, read; take it out, come back, read. {reps} times. The shim "
        "pushes the tip by exactly its thickness, so thickness / reading change = um per "
        "division, stylus angle included. Needs only machine repeatability (~1 um), not "
        "machine accuracy.",
        f"Indicator tip on the pin ({_dir(t, 1)} into it), shim + micrometer at hand", "shim",
        tuple(steps), touch=t, fence=Fence(max_out_mm=gap + 0.01, clear_mm=0.6))


def scale_block(t: TouchSpec = TY, clear: float = 60.0, short_of: float = 2.0) -> Test:
    """Machine travel against a 1-2-3 block: touch the 1 in side, turn the block to its 3 in
    side, touch again. The machine moves 2 in (50.8 mm) plus whatever the indicator says."""
    dl = (BLOCK_LONG_IN - BLOCK_SHORT_IN) * 25.4
    t = replace(t, max_travel_mm=short_of + 3.0)
    chunks = [10.0] * int(clear // 10) + ([clear % 10] if clear % 10 else [])
    come_in = clear - dl - 0.15 - short_of  # stop `short_of` mm before the long side's contact
    cin = [10.0] * int(come_in // 10) + ([round(come_in % 10, 4)] if come_in % 10 else [])
    steps: list = [
        Prompt(f"Setup: 1-2-3 block standing on the table between pin and indicator tip, its "
               f"{BLOCK_SHORT_IN:g} in side along {t.axis} (3 in side across, 2 in tall), square to "
               f"the axis, touching the tip without moving the needle. Pin within ~4 mm of the "
               f"block, at a height that meets its face. Then check {clear + 15:g} mm of clear "
               f"travel {_dir(t, -1)}. Continue when ready."),
        TouchOff(), Read("short 1"), away(t, 1.0, 60), TouchOff(), Read("short 2"),
        Path(tuple(away(t, c, 1000) for c in chunks)),
        Prompt(f"Turn the block so its {BLOCK_LONG_IN:g} in side runs along {t.axis} (1 in across, "
               "still 2 in tall), square, touching the tip without moving the needle. Hand out "
               "of the camera view, then Continue. The pin stops "
               f"{short_of:g} mm short and feels for the block."),
        Path(tuple(into(t, c, 300) for c in cin)),
        TouchOff(), Read("long 1"), away(t, 1.0, 60), TouchOff(), Read("long 2")]
    return Test(
        "S1-block-scale", f"{t.axis} travel against a 1-2-3 block (2 in)",
        f"Touch the block's {BLOCK_SHORT_IN:g} in side twice, turn it to its {BLOCK_LONG_IN:g} in "
        f"side, touch twice. Controller travel between the two (plus the indicator's "
        f"difference) vs {dl:.1f} mm = scale error of the axis over 2 in. Only short-to-long: "
        "the machine never drives toward the tip without a touch-off.",
        f"1-2-3 block between pin and tip, {clear + 15:g} mm clear {_dir(t, -1)}", "block",
        tuple(steps), touch=t,
        fence=Fence(max_out_mm=clear + 0.01, max_step_mm=10.0, max_feed=1000.0))


def on_axis(test: Test, t: TouchSpec) -> Test:
    """Same test on another setup: keeps the test's own touch settings (preload, travel),
    takes the axis and direction from the setup, and gets a key of its own."""
    return replace(test, key=f"{test.key}-{t.axis}{'+' if t.toward > 0 else '-'}",
                   touch=replace(test.touch, axis=t.axis, toward=t.toward))


def machine_tests(t: TouchSpec, reversal_mm: float = 0.1) -> list[Test]:
    return [m_repeat(t), m_reversal(t, d=reversal_mm), m_step_loop(t), m_speed(t), m_excursion(t), m_drift(t)]


# ---- 2. machine tests (one axis, indicator senses that axis) -----------------------------
def m_repeat(t: TouchSpec = TY, n: int = 10) -> Test:
    steps: list = [TouchOff(), Read("P0 0")]
    for k in range(1, n + 1):
        steps += [Path((away(t, 0.4, 300), into(t, 0.4, 60))), Read(f"P0 {k}")]
    return Test(
        "M1-repeat", "Repeatability, same direction",
        "Leave 0.4 mm and come back to P0 the same way, 10 times. Spread = repeatability.",
        "Indicator tip in front of the pin", "repeat", tuple(steps))


def m_reversal(t: TouchSpec = TY, n: int = 10, d: float = 0.1) -> Test:
    steps: list = [TouchOff()]
    for k in range(n):
        steps += [Path((away(t, d, 30), into(t, d, 30))), Read(f"arrive-in {k}"),
                  Path((into(t, d, 30), away(t, d, 30))), Read(f"arrive-out {k}")]
    return Test(
        "M2-reversal", "Lost motion on reversal (backlash)",
        "Arrive at P0 alternately moving in and moving out. The difference between the "
        "two groups is lost motion; each group's spread is repeatability.",
        "Indicator tip in front of the pin", "reversal", tuple(steps))


def m_step_loop(t: TouchSpec = TY, start: float = 0.15, end: float = 0.2, step: float = 0.025,
                loops: int = 2) -> Test:
    n = int(round((start + end) / step))
    steps: list = [TouchOff(), away(t, start, 10), Read("loop start")]
    for lp in range(loops):
        for k in range(1, n + 1):
            steps += [into(t, step, 10), Read(f"L{lp} in {-start + k * step:+.3f}")]
        for k in range(1, n + 1):
            steps += [away(t, step, 10), Read(f"L{lp} out {end - k * step:+.3f}")]
    steps.append(into(t, start, 10))
    return Test(
        "M3-step-loop", "Single microsteps in and out (linearity, microstep error, hysteresis)",
        f"{loops} loops of {n} single 0.025 mm steps in, then out. Reading vs commanded: "
        "slope = gain check, residual pattern repeating every 0.2 mm = microstep error, "
        "gap between in and out = hysteresis.",
        "Indicator tip in front of the pin", "linearity", tuple(steps),
        fence=Fence(max_in_mm=end + 0.001))


def m_speed(t: TouchSpec = TY, feeds: tuple[float, ...] = (10, 30, 100, 300, 600),
            reps: int = 3, d: float = 0.1) -> Test:
    steps: list = [TouchOff()]
    for f in feeds:
        steps.append(Capture(f"F{f:g}", True))
        for k in range(reps):
            steps += [Path((into(t, d, f), away(t, d, f))), Read(f"F{f:g} arrive-out {k}"),
                      Path((away(t, d, f), into(t, d, f))), Read(f"F{f:g} arrive-in {k}")]
        steps.append(Capture(f"F{f:g}", False))
    return Test(
        "M4-speed", "Does speed change where it stops?",
        "In-out cycles of 0.1 mm at 10 to 600 mm/min, recorded on every frame. Final "
        "position vs speed, plus overshoot/ringing from the frame series.",
        "Indicator tip in front of the pin", "speed", tuple(steps))


def m_excursion(t: TouchSpec = TY, dists: tuple[float, ...] = (1, 5, 25, 50), reps: int = 2) -> Test:
    steps: list = [Prompt(f"Check there is at least {max(dists) + 10:g} mm of clear travel "
                          f"moving the pin AWAY from the indicator ({t.axis}"
                          f"{'+' if t.toward < 0 else '-'}), nothing in the way. Continue when clear."),
                   TouchOff(), Read("P0 start")]
    for d in dists:
        for k in range(reps):
            chunks = [min(10.0, d - i * 10.0) for i in range(int((d + 9.999) // 10))]
            out = [away(t, c, 1000) for c in chunks]
            back = [into(t, c, 1000) for c in reversed(chunks)]
            back[-1] = into(t, chunks[0] - 0.3, 1000)  # last 0.3 mm slowly, touch-off direction
            steps += [Path(tuple(out + back + [into(t, 0.3, 60)])), Read(f"return {d:g} {k}")]
    return Test(
        "M5-excursion", "Coming back after travelling away",
        "Go 1, 5, 25, 50 mm away at 1000 mm/min and come back (last 0.3 mm slow). "
        "Return error vs distance: belt stretch, pulley eccentricity, step loss.",
        "Indicator tip in front of the pin, clear travel behind", "excursion", tuple(steps),
        fence=Fence(max_out_mm=max(dists) + 0.01, max_step_mm=10.0, max_feed=1000.0))


def m_drift(t: TouchSpec = TY, minutes: float = 10, every: float = 5) -> Test:
    return Test(
        "M6-drift", "Sitting still at P0",
        f"Hold P0 for {minutes:g} min, a reading every {every:g} s, then touch off again. "
        "Thermal and holding drift; the second touch-off shows how far contact moved.",
        "Indicator tip in front of the pin", "drift",
        (TouchOff(), Hold("hold", minutes * 60, every), TouchOff(), Read("re-touch")))


# ---- 3. force (hand-applied with the force gauge) -------------------------------------------
def _hand_force(key: str, title: str, purpose: str, where: str, push: str,
                loads: tuple[float, ...], setup: str) -> Test:
    steps: list = [Prompt(f"Hold the force gauge ready on {where}. Push {push}. Each load: "
                          "press Continue, push and HOLD steady while the screen says HOLD, "
                          "then type the force the gauge showed."),
                   TouchOff(), Hold("zero 0", 3, 0)]
    for k, n in enumerate(loads):
        steps += [Prompt(f"Next: about {n:g} N. Press Continue, then push and hold."),
                  Hold(f"HOLD {k} {n:g} N", 4, 0),
                  Prompt("Release. Type the force you held.", f"force_N_{k}", "N"),
                  Hold(f"zero {k + 1}", 3, 0)]
    return Test(key, title, purpose, setup, "stiffness", tuple(steps))


def f_mount_hand(t: TouchSpec = TY, loads: tuple[float, ...] = (5, 10, 15, 10, 5),
                 push: str = "toward the pin (+Y), on the indicator body") -> Test:
    """How much the indicator's own mount gives. Machine standing still: only the mount
    and indicator are loaded, so any reading change is mount give, not machine."""
    return _hand_force(
        "F0-mount-hand", "Indicator mount give (machine still)",
        "Push the indicator's holder with the gauge, machine standing still: the reading "
        "change is the mount's own give (base, arm, plate, clamps). Sets how much of every "
        "other result could be the mount, and the floor for the stiffness test.",
        "the indicator body, right behind the dial", push, loads,
        "Indicator tip on the pin as for the other tests; force gauge in hand")


def f_stiffness_hand(t: TouchSpec = TY, loads: tuple[float, ...] = (10, 20, 30, 40, 30, 20, 10),
                     push: str = "toward the front (-Y), from behind the router") -> Test:
    return _hand_force(
        "F1-stiffness-hand", "Stiffness at the tool, hand-applied force",
        "Push the router with the gauge and hold; the indicator on the pin measures how far "
        "the tool moves. Deflection vs force = stiffness (N/um) and hysteresis.",
        "the router's collet nut", push, loads,
        "Indicator tip in front of the pin, force gauge in hand")


# ---- suites -------------------------------------------------------------------------------------
SETUPS: dict[str, tuple[str, TouchSpec]] = {
    "Y-": ("indicator in front of the pin: pin moves -Y into the tip", TY),
    "X+": ("indicator to the RIGHT of the pin: pin moves +X into the tip", TX_PLUS),
    "X-": ("indicator to the LEFT of the pin: pin moves -X into the tip", TX_MINUS),
}
DEFAULT_SETUP = "Y-"


LISTEN_S = 25.0


def sound_tests() -> list[Test]:
    """Guided sound baselines: nothing moves, every manual step is a prompt (Jamie, 2026-12-19)."""
    steps = [Prompt("Router OFF to start. Bit in the collet, clear of the plate, machine still. "
                    "Ear protection for the higher dials. Continue when ready.")]
    for d in range(1, 7):
        steps += [Prompt(f"Set the router dial to {d}, switch it ON, wait ~5 s for it to settle, then Continue. "
                         f"It records {LISTEN_S:g} s; keep quiet and still."),
                  Listen(f"spindle dial {d}", LISTEN_S)]
    steps += [Prompt("Switch the router OFF and set the dial back to 1. Continue once it has stopped.")]
    spindle = Test("S1-spindle-dials", "Spindle speed at every dial setting",
                   "The real speed at dials 1-6 (tooth-pass tone), for feeds per tooth and for the governor.",
                   "Router mounted, bit in, nothing near the bit; machine still.", "sound", tuple(steps),
                   contact=False)
    tap = Test("S2-tap", "Tap test: the spindle and bit's ringing frequencies",
               "Where chatter would sit: the bit/collet and router modes, from free ringing.",
               "Router OFF and stopped.", "sound",
               (Prompt("Router OFF and stopped. After Continue, tap the SIDE of the bit near its tip firmly "
                       "with a screwdriver handle: 5 taps, about 2 s apart."),
                Listen("tap bit", 14.0),
                Prompt("After Continue, tap the router BODY near the collet 3 times, about 2 s apart."),
                Listen("tap router body", 9.0)),
               contact=False)
    return [spindle, tap, motion_sound()]


def motion_sound() -> Test:
    """S3: the machine's own sound with the router off: X and Y each way at three feeds, Z up
    and down above the start, and short start-stop moves. Everything returns to the start;
    Z first goes up 5 mm and never below the start. Diagonal moves need a combined-axis step
    (not in the suite language yet)."""
    steps: list = [Prompt("Router OFF. The bit at least 10 mm above the plate and 25 mm clear of "
                          "anything in every X/Y direction (no clamps, no fixtures). Keep quiet during "
                          "the moves. Continue to start moving."),
                   Move("Z", 5.0, 600.0)]
    for axis in ("X", "Y"):
        for feed in (300.0, 1000.0, 2500.0):
            reps = max(1, math.ceil(4.0 / (40.0 / feed * 60.0)))
            steps.append(Path(tuple(m for _ in range(reps) for m in (Move(axis, 20.0, feed), Move(axis, -20.0, feed)))))
    for feed in (300.0, 1000.0):
        steps.append(Path((Move("Z", 5.0, feed), Move("Z", -5.0, feed)) * 2))
    steps.append(Path(tuple(m for _ in range(8) for m in (Move("X", 1.0, 1000.0), Move("X", -1.0, 1000.0)))))
    steps.append(Move("Z", -5.0, 600.0))
    fence = Fence(max_in_mm=0.25, max_out_mm=21.0, max_lateral_mm=21.0, clear_mm=0.6,
                  max_lateral_clear_mm=21.0, max_feed=2500.0, max_step_mm=20.0, allow_z=True)
    return Test("S3-motion", "The machine's own sound: axes moving, router off",
                "What the steppers and rails sound like at each feed and axis, so the cutting "
                "measures can tell motion from cutting.",
                "Router OFF; bit 10 mm up with 25 mm clear all round.", "sound", tuple(steps),
                fence=fence, contact=False)


def suites(setup: str = DEFAULT_SETUP) -> dict[str, list[Test]]:
    """Every suite, built for the indicator setup on the machine. Every move that should go
    into the tip goes along that setup's axis and direction."""
    if setup not in SETUPS:
        raise ValueError(f"unknown setup {setup!r}; one of {', '.join(SETUPS)}")
    t = SETUPS[setup][1]
    base = {
        "calibrate": [cal_free_noise(t), cal_dial_scale(), cal_contact_noise(t), cal_step_response(t),
                      cal_gain_crown(t)],
        "gain": [gain_shim(t)],
        # X: the 0.2 mm the C5 return pass hinted at needs reversals longer than that
        "machine": machine_tests(t, reversal_mm=0.1 if t.axis == "Y" else 0.25),
        "scale": [scale_block(t)],
        "force": [f_mount_hand(t, push=f"{_dir(t, -1)} on the indicator body (toward the pin)"),
                  f_stiffness_hand(t, push=f"{_dir(t, 1)} (the way the pin moves into the tip)")],
        "extras": [cal_reader_vs_eye(t)],
        "sound": sound_tests(),
        **new_suites(t, with_gauge=True),
    }
    if setup == DEFAULT_SETUP:  # Y keeps its historical keys
        return base
    label = SETUPS[setup][0]
    return {name: [replace(on_axis(x, t), setup=x.setup.replace("Indicator tip in front of the pin", label))
                   if x.contact else x for x in tests] for name, tests in base.items()}


def all_tests() -> dict[str, Test]:
    out: dict[str, Test] = {}
    for setup in SETUPS:
        for tests in suites(setup).values():
            for t in tests:
                out[t.key] = t
    return out
