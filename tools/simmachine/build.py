"""Build the simulated machine from a profile: MachineParams, controller, instruments, bench.

    bench_for("haas-vf-2")      -> sim.SimBench for that preset (or configure option)
    bench_for(None)             -> the default machine (the Shapeoko 4 XL, its fitted model)
    params_for(spec)            -> machine_model.MachineParams (+ provenance, missing terms)

The fitted Shapeoko is the belt model's instance: params_for() takes models/shapeoko4xl.json whole
through drives.belt_instance() (the drive-type terms a belt does not have stay 0), and the
provenance says which of its loop terms are machine_model.Loop defaults (the file's
sources.loop_defaults).
"""
from __future__ import annotations

import re
from dataclasses import replace

import service as _service
from machine_model import MachineParams
from simmachine import controllers, drives
from simmachine.layout import layout_for
from simmachine.spec import AXES, MODELS, SimSpec, spec_for

# Error-term keys in sim.errors (PROCESS.md): the profile param name where one exists, otherwise
# "<axis>.<machine_model field>" (Y.trip_A_um, Y.loop.band_N); a bare field applies to every axis.
PROFILE_TERMS = {"lost_motion_{a}_um": "lost_motion_um", "stiffness_{a}_n_per_mm": "stiffness_N_per_mm",
                 "pitch_error_{a}_um_per_m": "pitch_error_um_per_m", "periodic_error_{a}_um": "periodic_amp_um"}
GLOBAL_TERMS = {"servo_lag_s": "follow_lag_s", "loop_stiffness_n_per_mm": "stiffness_N_per_mm"}
LOOP_FIELDS = {"stiffness_N_per_mm", "toe_um", "band_N", "seat_um", "creep_frac", "creep_tau_s"}
AXIS_FIELDS = {"lost_motion_um", "repeat_sigma_um", "full_step_mm", "full_step_amp_um", "half_step_amp_um", "trip_A_um",
               "trip_L_mm", "overtravel_um_by_feed", "drift_um_per_min", "rev_mm", "periodic_amp_um",
               "pitch_error_um_per_m", "follow_lag_s"}


def _term(v, source_default: str) -> dict:
    if isinstance(v, dict) and "value" in v:
        return {"value": v["value"], "unit": v.get("unit", ""), "source": v.get("source") or source_default,
                "kind": v.get("kind") or "vendor"}
    return {"value": v, "unit": "", "source": source_default, "kind": "vendor"}


ROTARY_TERM = re.compile(r"(rotary_\w+|\w+_a_(arcsec|deg))")


def _applies_to(v) -> list[str] | None:
    """A term's "applies_to": "X, Y, Z" (Tormach's ball-screw accuracy, published once for all axes)."""
    at = v.get("applies_to") if isinstance(v, dict) else None
    if not at:
        return None
    axes = [a for a in re.split(r"[\s,]+", str(at).upper()) if a in AXES]
    return axes or None


def given_terms(spec: SimSpec) -> dict[str, dict]:
    """{axis: {model term: {"value", "source", "kind"}}} from the profile's params and sim.errors.
    A sim.errors entry that is not a model term is kept and listed in spec.unmodelled (vendor data the
    motion model has no term for: a machine-level accuracy, a cutting feed); one about the rotary
    (rotary_*, *_a_arcsec) is listed as a rotary term, and applies only when a rotary is fitted."""
    spec.unmodelled = []
    out: dict[str, dict] = {a: {} for a in AXES}
    for a in AXES:  # profile params with a source (spec._param rules: template defaults skipped)
        for pat, term in PROFILE_TERMS.items():
            p = spec.params.get(pat.format(a=a.lower()))
            if isinstance(p, dict) and p.get("value") is not None and p.get("confidence") != "default" \
                    and p.get("source") not in (None, "", "template"):
                out[a][term] = {"value": p["value"], "unit": p.get("unit", ""), "source": str(p["source"]),
                                "kind": p.get("confidence") or "estimated"}
    for k, p in spec.params.items():
        if k in GLOBAL_TERMS and isinstance(p, dict) and p.get("value") is not None \
                and p.get("confidence") != "default" and p.get("source") not in (None, "", "template"):
            for a in AXES:
                out[a][GLOBAL_TERMS[k]] = {"value": p["value"], "unit": p.get("unit", ""), "source": str(p["source"]),
                                           "kind": p.get("confidence") or "estimated"}
    for k, v in (spec.errors or {}).items():
        src = "sim.errors"
        t = _term(v, src)
        hit = False
        for a in AXES:
            for pat, term in PROFILE_TERMS.items():
                if k == pat.format(a=a.lower()):
                    for b in _applies_to(v) or [a]:
                        out[b][term] = t
                    hit = True
        if k in GLOBAL_TERMS:
            for a in AXES:
                out[a][GLOBAL_TERMS[k]] = t
            hit = True
        parts = k.split(".")
        if not hit and len(parts) >= 2 and parts[0] in AXES:
            field = parts[-1]
            if (parts[1:] == [field] and field in AXIS_FIELDS) or (parts[1] == "loop" and field in LOOP_FIELDS):
                out[parts[0]][field] = t
                hit = True
        if not hit and k in AXIS_FIELDS | LOOP_FIELDS:
            for a in AXES:
                out[a][k] = t
            hit = True
        if not hit and ROTARY_TERM.fullmatch(k):
            spec.unmodelled.append({"term": k, **t, "why": "a rotary term" + (
                "" if spec.rotary else ": no rotary is fitted")})
            hit = True
        if not hit:
            spec.unmodelled.append({"term": k, **t, "why": "not a term of the motion model; kept as data"})
    return out


def _per_axis(v, a: str):
    return v.get(a) if isinstance(v, dict) else v


def params_for(spec: SimSpec) -> tuple[MachineParams, list[dict], list[str]]:
    """The machine model for a spec: (MachineParams, provenance rows, missing terms)."""
    prov, missing = list(spec.provenance), []
    if spec.fitted:
        spec.unmodelled = [{"term": k, **_term(v, "sim.errors"), "why": f"models/{spec.fitted} is taken whole; "
                            "this entry is one of its sources or beside it"} for k, v in (spec.errors or {}).items()]
        fit = MachineParams.load(MODELS / spec.fitted)
        notes = (fit.sources or {}).get("loop_defaults", {})
        axes = []
        for ax in fit.axes:
            axes.append(drives.belt_instance(ax))
            prov.append({"term": f"{ax.name}.drive", "value": "belt (fitted instance)", "unit": "",
                         "source": f"models/{spec.fitted}", "kind": "measured"})
            if ax.name in notes:
                prov.append({"term": f"{ax.name}.loop", "value": None, "unit": "", "source": notes[ax.name], "kind": "default"})
        return replace(fit, axes=tuple(axes)), prov, missing
    given = given_terms(spec)
    axes = []
    motors_by = spec.drive.get("motors_by_axis") or {}
    for a in AXES:
        drive = spec.drive.get(a) or "belt"
        motor = motors_by.get(a) or spec.drive.get("motors") or "stepper_open"
        rev = _per_axis(spec.drive.get("lead_mm") or spec.drive.get("rev_mm"), a)
        p, rows, miss = drives.axis_params(a, spec.axes[a], spec.travel[a], drive, motor, given[a],
                                           grade=_per_axis(spec.drive.get("grade"), a), nut=_per_axis(spec.drive.get("nut"), a),
                                           rev_mm=float(rev) if rev else None)
        axes.append(p)
        prov += rows
        missing += [f"{a}.{m}" for m in miss]
    missing += [f"{r['term']} ({r['source']})" for r in spec.provenance
                if r["term"].startswith("A.") and r["kind"] == "default"]  # the rotary's unpublished terms
    mp = MachineParams(name=spec.name, kind=spec.kind, controller=spec.controller_text or spec.family,
                       junction_deviation_mm=spec.junction_deviation_mm, axes=tuple(axes),
                       sources={"built_from": f"studioapi/library/{spec.file} ({spec.id}) by simmachine"})
    return mp, prov, missing


def bench_for(mid: str | None = None, realistic: bool = True, seed: int = 0, options: list[str] | None = None):
    """sim.SimBench for a machine id (None: the default). Attaches .machine (the spec), .provenance,
    .missing, .controller_how. realistic=False: the instant, perfect FakeGrbl (gserve --ideal)."""
    from sim import SimBench
    spec = spec_for(mid, options=options)
    params, prov, missing = params_for(spec)
    lay = layout_for(spec.travel if not spec.fitted else tuple(a.travel_mm for a in params.axes), spec.bed)
    if realistic:
        grbl, how = controllers.make(spec, params, seed)
    else:
        grbl, how = None, "ideal"
    b = SimBench.for_studio(realistic=realistic, seed=seed, grbl=grbl, layout=lay)
    if hasattr(b.grbl, "probe_ref"):
        b.grbl.probe_ref = b.probe
    sd = (spec.spindle or {}).get("dial")
    if isinstance(sd, dict) and sd:
        b.spin_rpm = {int(k): float(v) for k, v in sd.items()}
    b.machine, b.params, b.provenance, b.missing, b.controller_how, b.layout = spec, params, prov, missing, how, lay
    b.stand_in_why = getattr(grbl, "stand_in_why", None) if grbl is not None else None
    return b


def apply_process(b) -> None:
    """Point the process-wide machine constants at the simulated machine: the homed box, positions
    and the twin read service.TRAVEL_MM, and jogs snap to service.STEP_MM. The dicts are updated in
    place (twin.py and positions.py hold the same objects). Only for a --sim server: one simulated
    machine per process, never the real machine's server."""
    p = getattr(b, "params", None)
    if p is None:
        return
    for a in p.axes:
        _service.TRAVEL_MM[a.name] = float(a.travel_mm)
        step = 1.0 / float(a.steps_per_mm)
        # jogs snap to whole steps; the Shapeoko's 0.025 / 0.005 stay where they are whole steps
        cur = _service.STEP_MM.get(a.name, step)
        _service.STEP_MM[a.name] = cur if abs(cur / step - round(cur / step)) < 1e-9 else step
