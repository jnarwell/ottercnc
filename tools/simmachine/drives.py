"""Error models by drive type and motor type: how each axis moves and errs, as machine_model.AxisParams.

Structure (which terms a drive has), from how the mechanism works:

  belt         lost motion (tooth clearance + belt stretch wind-up), run lag that grows with the
               run since the last reversal (load sharing along the belt), arrival overtravel vs feed,
               slow drift, step-cycle error of the stepper, scatter; stiffness loop. Periodic error
               per pulley turn: none published (left 0).
  lead_screw   lost motion (nut clearance; ~0 with an anti-backlash nut until the load beats its
               preload), cumulative lead error (scale), stepper step-cycle error; stiffness loop.
  ball_screw   lost motion (axial clearance: grade G0..G3 precision / rolled), cumulative lead error
               (accuracy grade C3..C10, e300), variation per revolution (v2pi, once per screw turn:
               needs the lead), stiffness loop.
  rack_pinion  lost motion (gear backlash), cumulative pitch error along the rack, stiffness loop.
  motors       stepper_open: step-cycle error within each full step (period rev_mm / 200);
               stepper_closed: the encoder corrects the step error (cyclic 0) and positions to one
               count (scatter = count / sqrt 12); servo: no step error, following lag 1/Kv while moving.

Values: the profile's numbers first (spec.py's precedence); otherwise TYPICAL below, every value
with its public source and kind "typical". A term with no public source is not invented: it is 0
and listed in `missing`. Where a source page refused automated reading and the number comes from a
search summary, the source says "(page text not read: search summary)".
"""
from __future__ import annotations

import math
from dataclasses import replace

from machine_model import AxisParams, Loop

SHAPEOKO = "models/shapeoko4xl.json (this project's Shapeoko 4 XL, Y axis, runs 2026-12-17 M1-M6 and 2026-12-18 gauge run 163238)"


def _t(value, unit: str, source: str, kind: str = "typical") -> dict:
    return {"value": value, "unit": unit, "source": source, "kind": kind}


# ---------------------------------------------------------------- typical values by drive type
TYPICAL: dict[str, dict[str, dict]] = {
    "belt": {
        # the one belt axis measured end to end: the Shapeoko 4 XL's Y (its X read 129.2 um in one run,
        # friction wind-up through the compliant drive; models/shapeoko4xl.json sources)
        "lost_motion_um": _t(3.33, "um", SHAPEOKO + ": M2 reversal x3 (3.36, 3.30, 3.33)", "typical (measured, this project)"),
        "repeat_sigma_um": _t(0.461, "um", SHAPEOKO + ": M1 repeat x3", "typical (measured, this project)"),
        "trip_A_um": _t(8.13, "um", SHAPEOKO + ": M5 excursion fit", "typical (measured, this project)"),
        "trip_L_mm": _t(6.96, "mm", SHAPEOKO + ": M5 excursion fit", "typical (measured, this project)"),
        "overtravel_um_by_feed": _t([[10.0, 0.0], [30.0, 0.05], [100.0, 0.17], [300.0, 2.18], [600.0, 1.54]],
                                    "um by mm/min", SHAPEOKO + ": M4 speed", "typical (measured, this project)"),
        "drift_um_per_min": _t(0.237, "um/min", SHAPEOKO + ": M6 drift", "typical (measured, this project)"),
        "stiffness_N_per_mm": _t(74.2, "N/mm", SHAPEOKO + ": gauge cycles 73.9, 74.4 (machine + gauge + clamp in series)",
                                 "typical (measured, this project)"),
    },
    "lead_screw": {
        # rolled ACME / trapezoidal. Backlash with an anti-backlash nut: no public number (Thomson says
        # only "zero backlash" until the load exceeds the preload), so it stays 0 for that nut.
        "pitch_error_um_per_m": _t(250.0, "um/m",
                                   "Thomson lead screw spec sheet, rolled Precision Grade (SPR) lead accuracy '.003 in/ft' "
                                   "(76 um / 305 mm), https://www.slideshare.net/Electromate/thomson-leadscrew-specsheet"),
        "lost_motion_um_standard_nut": _t(100.0, "um",
                                          "McMaster-Carr M14 trapezoidal lead screw nut listing, 'maximum backlash of 0.1 mm' "
                                          "(page text not read: search summary; an upper bound)"),
    },
    "ball_screw": {
        # accuracy grades: THK, Conditions of the Ball Screw, Table 1/2 (JIS B 1192 / ISO 3408)
        "grade": {
            "C3": {"e300_um": _t(8.0, "um/300 mm", "THK Conditions of the Ball Screw, Table 2: C3 fluctuation/300 = 8 um, https://www.thk.com/eu/en/products/ball_screw/selection/0002/"),
                   "v2pi_um": _t(6.0, "um", "THK ibid., Table 2: C3 fluctuation/2pi = 6 um")},
            "C5": {"e300_um": _t(18.0, "um/300 mm", "THK ibid., Table 2: C5 fluctuation/300 = 18 um"),
                   "v2pi_um": _t(8.0, "um", "THK ibid., Table 2: C5 fluctuation/2pi = 8 um")},
            "C7": {"e300_um": _t(50.0, "um/300 mm", "THK ibid.: C7 travel distance error +-50 um / 300 mm; "
                                 "Carbide 3D Shapeoko 5 Pro specs 'Ballscrew Accuracy: +/- 50um per 300mm'")},
            "C10": {"e300_um": _t(210.0, "um/300 mm", "THK ibid.: C10 +-210 um / 300 mm")},
        },
        # axial clearance. THK labels both tables um; the values are mm-scale (0.1 um on a rolled screw is
        # not physical): read as mm, i.e. 100 um for a 14-28 mm rolled screw
        "lost_motion_um": {
            "preloaded": _t(0.0, "um", "THK ibid., Table 10: precision screw clearance G0 '0 or less' (preloaded)"),
            "standard": _t(100.0, "um", "THK ibid., Table 12: rolled ball screw, shaft 14 to 28 mm, axial clearance "
                                         "maximum 0.1 (table says um, read as mm); an upper bound"),
        },
    },
    "rack_pinion": {
        "pitch_error_um_per_m": _t(15.0, "um/m", "Schneeberger helical racks, best grade Q4: 'Cumulative pitch error fp = 15um / 1000mm', "
                                    "https://www.schneeberger.com/en/fr/products/gear-racks/helical-toothed/ (lower grades are larger)"),
        "lost_motion_um": _t(31.0, "um", "rack, pinion and gearbox catalog 'Geared to a higher standard' (2012), helical ZR-PH series "
                              "standard backlash 31 to 57 um, low end, https://www.slideshare.net/slideshow/2012-rack-and-pinion-1/13767615 "
                              "(page text not read: search summary)"),
    },
}

MOTOR_TYPICAL: dict[str, dict[str, dict]] = {
    "stepper_open": {
        # the step-cycle error measured on the Shapeoko's Y (40 mm per motor turn), as a fraction of a turn;
        # Oriental Motor gives the bound: 'standard stepper motors have an accuracy of +-3 arc minutes (0.05 deg)'
        # (non-cumulative, no load), https://www.orientalmotor.com/stepper-motors/technology/stepper-motor-basics.html
        "full_step_amp_per_rev_mm": _t(0.27 / 40.0, "um per mm of travel per turn", SHAPEOKO + ": M3 step loop full-step 0.33, 0.22 um at 40 mm/turn"),
        "half_step_amp_per_rev_mm": _t(0.64 / 40.0, "um per mm of travel per turn", SHAPEOKO + ": M3 step loop half-step 0.58, 0.69 um at 40 mm/turn"),
    },
    "stepper_closed": {
        "counts_per_rev": _t(4000, "counts/turn", "Leadshine CL86 datasheet 'Encoder (lines / Rev.) 1000', x4 quadrature assumed, "
                              "https://www.oyostepper.com/images/upload/File/CL86.pdf"),
    },
    "servo": {
        "follow_lag_s": _t(round(1 / 28.3, 4), "s", "Pandilov, 'Optimizing the contouring accuracy of CNC milling machine with Double Ball Bar test', "
                            "Acta Technica Corviniensis XIII(3) 2020: 'Kv factor set up by the machine manufacturer, was 28.3 s-1'; "
                            "following lag = 1/Kv, https://acta.fih.upt.ro/pdf/2020-3/ACTA-2020-3-04.pdf"),
    },
}

DRIVES = tuple(TYPICAL)
MOTORS = tuple(MOTOR_TYPICAL)
# the loop shape (toe, hysteresis band, seating, creep) measured on the Shapeoko's Y with the gauge and
# clamp in series: the shape of any loop the simulated gauge reads unless a profile gives its own
LOOP_SHAPE = {"toe_um": 0.0, "band_N": 5.65, "seat_um": 25.0, "creep_frac": 0.0207, "creep_tau_s": 17.9}


def typical_terms(drive: str, motor: str, *, grade: str | None = None, nut: str | None = None,
                  rev_mm: float | None = None) -> tuple[dict, list[str]]:
    """The typical values for one axis {term: {"value", "unit", "source", "kind"}} and the terms with
    no public source (left at 0)."""
    if drive not in TYPICAL:
        raise ValueError(f"drive type {drive!r}: one of {', '.join(DRIVES)}")
    if motor not in MOTOR_TYPICAL:
        raise ValueError(f"motor type {motor!r}: one of {', '.join(MOTORS)}")
    T, out, missing = TYPICAL[drive], {}, []
    if drive == "belt":
        for k in ("lost_motion_um", "repeat_sigma_um", "trip_A_um", "trip_L_mm", "overtravel_um_by_feed",
                  "drift_um_per_min", "stiffness_N_per_mm"):
            out[k] = T[k]
        missing.append("periodic_amp_um (no published per-pulley-turn error)")
    elif drive == "lead_screw":
        out["pitch_error_um_per_m"] = T["pitch_error_um_per_m"]
        if (nut or "anti_backlash") == "standard":
            out["lost_motion_um"] = T["lost_motion_um_standard_nut"]
        else:
            missing.append("lost_motion_um (anti-backlash nut: no published number; 0)")
        missing += ["periodic_amp_um (no published wobble per turn)", "stiffness_N_per_mm (none published)"]
    elif drive == "ball_screw":
        g = T["grade"][grade or "C7"]
        e = g["e300_um"]
        out["pitch_error_um_per_m"] = _t(round(e["value"] / 0.3, 2), "um/m", e["source"] + f" ({e['value']:g} um / 300 mm)")
        if "v2pi_um" in g and rev_mm:
            out["periodic_amp_um"] = _t(g["v2pi_um"]["value"] / 2.0, "um (amplitude: half the v2pi band)", g["v2pi_um"]["source"])
        elif "v2pi_um" in g:
            missing.append("periodic_amp_um (the grade gives v2pi but the profile gives no lead)")
        out["lost_motion_um"] = T["lost_motion_um"][nut or "standard"]
        missing.append("stiffness_N_per_mm (no fetched ball-screw-machine stiffness)")
    elif drive == "rack_pinion":
        out["pitch_error_um_per_m"] = T["pitch_error_um_per_m"]
        out["lost_motion_um"] = T["lost_motion_um"]
        missing.append("stiffness_N_per_mm (none published)")
    M = MOTOR_TYPICAL[motor]
    if motor == "stepper_open":
        r = rev_mm or 0.0
        if r:
            for k, name in (("full_step_amp_per_rev_mm", "full_step_amp_um"), ("half_step_amp_per_rev_mm", "half_step_amp_um")):
                out[name] = _t(round(M[k]["value"] * r, 4), "um", M[k]["source"] + f" (scaled to {r:g} mm/turn)")
            out["full_step_mm"] = _t(r / 200.0, "mm", "1.8 deg stepper: 200 full steps per turn")
        else:
            missing.append("full/half step error (the profile gives no travel per motor turn)")
    elif motor == "stepper_closed" and rev_mm:
        c = M["counts_per_rev"]
        out["repeat_sigma_um"] = _t(round(rev_mm / c["value"] * 1000 / math.sqrt(12), 4), "um",
                                    c["source"] + " (one count, uniform: count / sqrt 12)")
    elif motor == "servo":
        out["follow_lag_s"] = M["follow_lag_s"]
    return out, missing


def axis_params(name: str, limits: dict, travel: float, drive: str, motor: str, given: dict | None = None,
                *, grade: str | None = None, nut: str | None = None, rev_mm: float | None = None) -> tuple[AxisParams, list[dict], list[str]]:
    """One axis' AxisParams: limits (steps_per_mm, max_rate_mm_min, accel_mm_s2) + travel, the drive's
    typical terms under the profile's `given` ones ({term: value or {"value", "source", "kind"}}).
    Returns (params, provenance rows, terms missing)."""
    typ, missing = typical_terms(drive, motor, grade=grade, nut=nut, rev_mm=rev_mm)
    terms = dict(typ)
    for k, v in (given or {}).items():
        terms[k] = v if isinstance(v, dict) else {"value": v, "unit": "", "source": "profile", "kind": "vendor"}
        missing = [m for m in missing if not m.startswith(k)]
    val = {k: v["value"] for k, v in terms.items()}
    loop = Loop(stiffness_N_per_mm=float(val.get("stiffness_N_per_mm", TYPICAL["belt"]["stiffness_N_per_mm"]["value"])),
                **{k: float(val.get(k, v)) for k, v in LOOP_SHAPE.items()})
    if "stiffness_N_per_mm" not in terms:
        b = TYPICAL["belt"]["stiffness_N_per_mm"]
        terms["stiffness_N_per_mm"] = {**b, "kind": "typical (instrument-bound: the gauge and clamp in series cap it)"}
    p = AxisParams(name=name, steps_per_mm=float(limits["steps_per_mm"]), max_rate_mm_min=float(limits["max_rate_mm_min"]),
                   accel_mm_s2=float(limits["accel_mm_s2"]), travel_mm=float(travel),
                   lost_motion_um=float(val.get("lost_motion_um", 0.0)), repeat_sigma_um=float(val.get("repeat_sigma_um", 0.0)),
                   full_step_mm=float(val.get("full_step_mm", 0.2)), full_step_amp_um=float(val.get("full_step_amp_um", 0.0)),
                   half_step_amp_um=float(val.get("half_step_amp_um", 0.0)), trip_A_um=float(val.get("trip_A_um", 0.0)),
                   trip_L_mm=float(val.get("trip_L_mm", 5.0)),
                   overtravel_um_by_feed=tuple(tuple(x) for x in val.get("overtravel_um_by_feed", ())),
                   drift_um_per_min=float(val.get("drift_um_per_min", 0.0)), loop=loop,
                   rev_mm=float(rev_mm or 0.0), periodic_amp_um=float(val.get("periodic_amp_um", 0.0)),
                   pitch_error_um_per_m=float(val.get("pitch_error_um_per_m", 0.0)),
                   follow_lag_s=float(val.get("follow_lag_s", 0.0)))
    prov = [{"term": f"{name}.{k}", **v} for k, v in terms.items()]
    return p, prov, missing


def belt_instance(fitted: AxisParams) -> AxisParams:
    """A fitted belt axis (models/shapeoko4xl.json) as the belt model's instance: the same AxisParams
    the belt model builds when every term is given (the drive-type terms a belt does not have stay 0)."""
    return replace(fitted, rev_mm=0.0, periodic_amp_um=0.0, pitch_error_um_per_m=0.0, follow_lag_s=0.0)
