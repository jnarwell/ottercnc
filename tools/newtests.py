"""Tests added 2026-12-18 (NEXT_TESTS items 4, 5, 6 and 8): M5b run-lag map, M7 position map,
G3 gauge with the dial on the spindle, H1 homing repeatability. suites.py lists them.
"""
from __future__ import annotations

from dataclasses import replace

from program import (Fence, GaugeDial, GoToStart, MarkStart, Path, Prompt, Read, Test, TouchOff,
                     TouchSpec, Trip, away, into)

TY = TouchSpec()

# ---- G3: force gauge loaded by the pin, dial on the spindle nut ------------------------------------
G3_CYCLES = (("cycle 1", 1.0, 0.025, 0.0), ("cycle 2", 1.0, 0.025, 0.0),
             ("cycle 3 + hold", 1.0, 0.025, 30.0), ("half load", 0.5, 0.025, 0.0))
G2_LOOP_N_PER_MM = 74.0  # G2 run 163238: force vs commanded travel, gauge + clamp + machine


def g3_gauge_dial(t: TouchSpec = TY, cap_n: float = 50.0,
                  cycles: tuple = G3_CYCLES, wait_s: float = 0.6) -> Test:
    g = GaugeDial(cycles, cap_n=cap_n, wait_s=wait_s)
    d = "+" if t.toward < 0 else "-"
    return Test(
        "G3-gauge-dial", f"Gauge loaded by the pin, dial on the spindle nut ({len(cycles)} cycles to {cap_n:g} N)",
        "As G2, but the dial reads the spindle's own movement at the collet nut. Commanded travel minus "
        "the dial = what the machine gave (belts, pulleys, gantry, Z plate); the dial = what the gauge, "
        "its clamp and the pin gave. Force over each gives the two stiffnesses separately, and the "
        "in/out gap of each shows where the hysteresis lives.",
        f"Force gauge clamped in front of the pin as for G2 (pin pushes {t.axis}{'-' if t.toward < 0 else '+'} into it), "
        f"pin jogged ONTO the gauge (2-5 N). Dial on the table, stylus on the collet nut along {t.axis}, "
        "preloaded about 5 div so the nut moving with the load runs INTO the stylus (it has ~0.7 mm of travel "
        "and the nut moves up to ~0.5 mm). Gauge display AND dial both in the camera view; gauge locked. "
        f"~0.5 mm clear {t.axis}{d} behind the pin.", "gauge_dial",
        (Prompt("Check: pin on the gauge (2-5 N), dial stylus on the collet nut and its needle readable, gauge "
                "display in view. The spindle will move up to ~0.6 mm, the dial stops the load at "
                f"{g.dial_max_div:g} div. Continue when ready."), g),
        touch=t, contact=False,
        fence=Fence(max_in_mm=g.max_approach_mm + g.max_past_mm, max_out_mm=g.max_backoff_mm + 0.01,
                    max_step_mm=0.1, max_feed=60.0))


# ---- M5b: run-lag map ------------------------------------------------------------------------------
RUNLAG_DISTS = (0.5, 1, 2, 5, 10, 25, 50, 100, 200)
RUNLAG_FEEDS = (300, 3000)


def m_runlag(t: TouchSpec = TY, dists: tuple[float, ...] = RUNLAG_DISTS,
             feeds: tuple[float, ...] = RUNLAG_FEEDS, reps: int = 2,
             wait_dist: float = 50.0, wait_s: float = 60.0) -> Test:
    trips: list = []
    for rep in range(reps):  # second pass in reverse order: slow drift does not look like distance
        for dd in (dists if rep % 2 == 0 else tuple(reversed(dists))):
            for f in feeds:
                trips += [Trip(dd, f, 0.0, "in", rep), Trip(dd, f, 0.0, "out", rep)]
    if wait_s > 0:
        for f in feeds:
            trips += [Trip(wait_dist, f, wait_s, "in", 0), Trip(wait_dist, f, 0.0, "in", reps)]  # + a control
    return Test(
        "M5b-run-lag", "Run-lag map: return error vs distance, speed, arrival direction and waiting",
        f"Trips of {', '.join(f'{x:g}' for x in dists)} mm away from P0 and back at "
        f"{' and '.join(f'{f:g}' for f in feeds)} mm/min, arriving moving in and moving out, x{reps}; "
        f"plus a {wait_s:g} s wait at {wait_dist:g} mm. Each return is read against a reading just before "
        "its own trip (taken after a slow 0.1 mm out-and-in, so every reference arrived moving in), "
        "so slow drift and the previous trip drop out. Friction/belt: depends on distance and arrival, not speed "
        "or wait. Thermal: grows with speed and time. Cable/drag chain: depends on where the carriage went. "
        "Trips that do not fit the travel available (homed box less any keep-out zones) are skipped and listed.",
        "Indicator tip in front of the pin, clear travel behind (homed: checked automatically)", "runlag",
        (TouchOff(), Read("P0 start"), *trips),
        fence=Fence(max_out_mm=max(dists) + 0.01, max_step_mm=10.0, max_feed=float(max(feeds))))


# ---- M7: position map (one run per indicator position) ----------------------------------------------
def m_position(t: TouchSpec = TY, n_repeat: int = 5, n_rev: int = 5, d: float = 0.1) -> Test:
    steps: list = [TouchOff(), Read("P0 0")]
    for k in range(1, n_repeat + 1):
        steps += [Path((away(t, 0.4, 300), into(t, 0.4, 60))), Read(f"P0 {k}")]
    for k in range(n_rev):
        steps += [Path((away(t, d, 30), into(t, d, 30))), Read(f"arrive-in {k}"),
                  Path((into(t, d, 30), away(t, d, 30))), Read(f"arrive-out {k}")]
    steps.append(away(t, 1.0, 60))  # leave the tip free: the indicator is moved next
    return Test(
        "M7-position", "Position map: repeatability and lost motion here (run once per position)",
        "A fixed dial only sees the axis where the pin meets it, so the map is built one position at a "
        f"time: M1-style returns (x{n_repeat}) and M2-style reversals (x{n_rev}) here, stored with the "
        "machine position. Run it again after moving the indicator; the summary lists every position "
        "of the day. Gives repeatability and lost motion vs position; not absolute accuracy (each "
        "re-mount has its own zero).",
        f"Machine homed. Indicator re-mounted at the next position along {t.axis} (e.g. every 50 mm, "
        "out of any keep-out zone), pin jogged ~1 mm in front of its tip, dial re-locked", "position",
        tuple(steps))


# ---- H1: homing repeatability (one run per homing) ---------------------------------------------------
H1_TOUCH = replace(TY, max_travel_mm=4.0)  # start point is 1.5 mm off + homing error


def h1_reference(t: TouchSpec = TY, away_mm: float = 1.5) -> Test:
    t = replace(t, max_travel_mm=H1_TOUCH.max_travel_mm)
    return Test(
        "H1a-home-ref", "Homing repeatability: reference (start of a series)",
        f"After homing: touch off, read, store P0 + {away_mm:g} mm as the series start point (machine "
        "coordinates). Then press Home and run H1 repeat, x5.",
        "Machine HOMED, pin jogged ~1 mm in front of the indicator tip, dial locked", "homing",
        (TouchOff(), Read("P0 0"), Path((away(t, 0.4, 300), into(t, 0.4, 60))), Read("P0 1"),
         MarkStart(away_mm), away(t, 1.0, 60)), touch=t)


def h1_repeat(t: TouchSpec = TY) -> Test:
    t = replace(t, max_travel_mm=H1_TOUCH.max_travel_mm)
    return Test(
        "H1b-home-repeat", "Homing repeatability: one cycle (press Home before each)",
        "Drives from home to the stored start point (X/Y at the top, then Z down), touches off and "
        "reads. Where the indicator's surface lands in machine coordinates, against the reference, "
        "is the homing error along this axis (dial-resolved, not step-resolved).",
        "Machine JUST HOMED (press Home before each run), H1 reference done this session, indicator "
        "untouched since", "homing",
        (GoToStart(), TouchOff(), Read("P0 0"), Path((away(t, 0.4, 300), into(t, 0.4, 60))), Read("P0 1"),
         away(t, 1.0, 60)), touch=t, fence=Fence(allow_goto=True))


def new_suites(t: TouchSpec, with_gauge: bool) -> dict[str, list[Test]]:
    out = {"run-lag": [m_runlag(t)], "position": [m_position(t)],
           "home-ref": [h1_reference(t)], "home-repeat": [h1_repeat(t)]}
    if with_gauge:  # along the setup's axis, like every other test
        out = {"gauge-dial": [g3_gauge_dial(t)], **out}
    return out
