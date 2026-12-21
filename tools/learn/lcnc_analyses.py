"""Learn analyses for LinuxCNC machines that need only what the controller already reports
(through studio-bridge): its configuration, and following error / joint positions recorded while
the operator moves the machine at LinuxCNC's own UI. Studio commands nothing for these, so they
run at watch level.

Same contract as learn.analyses: (result, ctx) -> [proposal]. Registered into ANALYSES there.

  linuxcnc_config  result {"machine": <bridge machine description>}
  servo_lag        result {"sample": <bridge `sample` reply>}  (t, joint_pos, ferror, joint_axis)
  axis_map         result {"sample": ...}
  loop_stiffness   result {"pushes": [{"axis": "X", "force_N": 20.0, "ferror_mm": 0.004}, ...]}

The physics is servo_ferror.py (techniques.md section 4). Honesty rules: an open-loop machine
(f-error ~0) gives no servo numbers (NoData, saying why); user-space polling sees lag and
friction only, never chatter (Nyquist is stated in the note).
"""
from __future__ import annotations

import numpy as np

import servo_ferror as SF


from learn.analyses import NoData, _prop  # noqa: E402 (learn.analyses defines both before importing us)

MOVE_MM = 1.0  # a joint "moved" if its position spans more than this
OPEN_LOOP_MM = 1e-6


def linuxcnc_config(result: dict, ctx: dict) -> list[dict]:
    from controllers.lcnc_profile import draft_params
    m = result.get("machine")
    if not m:
        raise NoData("no machine description from the bridge")
    out = []
    for key, p in draft_params(m, ctx.get("date") or "").items():
        out.append(_prop(key, p["value"], {**ctx, "source": p["source"]}, sigma=p["sigma"],
                         confidence=p["confidence"], note=f"from controller config: {p['_note']}"))
    if not out:
        raise NoData("the INI gives no axis limits, rates or scales")
    return out


def _arrays(result: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, list]:
    s = result.get("sample") or {}
    t = np.asarray(s.get("t") or [], float)
    if t.size < 16:
        raise NoData("fewer than 16 samples: record longer while the machine moves")
    pos = np.asarray(s["joint_pos"], float)
    fe = np.asarray(s["ferror"], float)
    keep = np.concatenate([[True], np.diff(t) > 0])  # duplicate timestamps from a busy poll
    return t[keep], pos[keep], fe[keep], list(s.get("joint_axis") or [])


def servo_lag(result: dict, ctx: dict) -> list[dict]:
    t, pos, fe, ja = _arrays(result)
    if np.max(np.abs(fe)) < OPEN_LOOP_MM:
        raise NoData("following error stayed ~0: this machine feeds the commanded position back (step/dir "
                      "without encoders), so f-error measures nothing here; servo lag needs encoder feedback")
    hz = float((len(t) - 1) / (t[-1] - t[0])) if t[-1] > t[0] else 0.0
    lag, acc, fric, r2s = {}, {}, {}, []
    for j, a in enumerate(ja):
        if not a or a in lag or np.ptp(pos[:, j]) < MOVE_MM:
            continue
        f = SF.fit_loop(t, pos[:, j], fe[:, j])
        lag[a], acc[a], fric[a] = round(f.c_v, 7), round(f.c_a, 9), round(f.c_f, 7)
        r2s.append(f.r2)
    if not lag:
        raise NoData(f"no axis moved more than {MOVE_MM} mm during the recording: move each axis back and forth "
                     "at the machine while Studio records")
    conf = "measured" if min(r2s) > 0.9 else "estimated"
    note = (f"fit of f-error on velocity, acceleration and direction over {len(t)} samples at ~{hz:.0f} Hz "
            f"(R2 min {min(r2s):.2f}); sees lag and friction, not modes above {hz / 2:.0f} Hz")
    return [_prop("servo_lag_s", lag, ctx, confidence=conf, note=note),
            _prop("servo_accel_lag_s2", acc, ctx, confidence="estimated", note=note),
            _prop("servo_friction_mm", fric, ctx, confidence="estimated", note=note)]


def axis_map(result: dict, ctx: dict) -> list[dict]:
    t, pos, fe, ja = _arrays(result)
    moved = [j for j in range(pos.shape[1]) if np.ptp(pos[:, j]) >= MOVE_MM]
    if not moved:
        raise NoData(f"no joint moved more than {MOVE_MM} mm: jog each axis in turn at the machine while Studio records")
    out: dict[str, list[int]] = {}
    notes = []
    for j in moved:
        a = ja[j] if j < len(ja) and ja[j] else f"J{j}"
        out.setdefault(a, []).append(j)
    for a, js in out.items():
        if len(js) > 1:
            d = np.max(np.abs(pos[:, js[0]] - pos[:, js[1]]))
            notes.append(f"{a} on joints {js}: commanded positions tracked within {d * 1000:.1f} um")
    bad = [a for a in out if a.startswith("J")]
    if bad:
        raise NoData(f"joints {bad} moved but the kinematics give no axis for them (non-trivial kinematics)")
    return [_prop("axis_map", out, ctx, confidence="measured",
                  note="joints seen moving while the operator jogged; " + ("; ".join(notes) or "no gantry pairs"))]


def loop_stiffness(result: dict, ctx: dict) -> list[dict]:
    pushes = result.get("pushes") or []
    by: dict[str, list] = {}
    for p in pushes:
        by.setdefault(str(p["axis"]).upper(), []).append((float(p["force_N"]), float(p["ferror_mm"])))
    k = {}
    for a, rows in by.items():
        if len(rows) >= 3:
            k[a] = round(SF.load_stiffness([r[0] for r in rows], [r[1] for r in rows]), 2)
    if not k:
        raise NoData("need at least 3 pushes with different forces on one axis (force gauge reading + f-error)")
    return [_prop("loop_stiffness_n_per_mm", k, ctx, confidence="measured",
                  note="servo stiffness at the feedback device (motor encoder: not the frame; scale: drive train)")]


ANALYSES = {"linuxcnc_config": linuxcnc_config, "servo_lag": servo_lag, "axis_map": axis_map,
            "loop_stiffness": loop_stiffness}


def _register() -> None:
    from learn import analyses
    analyses.ANALYSES.update(ANALYSES)


_register()
