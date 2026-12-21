"""Every auto-check value the learn catalog needs, read from the running app (audit 1, A1).

GET /api/learn/<id>/observations returns this dict; POST .../session/step with no body
"observations" uses it too, so the wizard passes machine-checked steps by itself. Each value
comes from the same place the Control workspace reads it (service status, dial reader, gauge
reader, audio health). A key is left out when the app cannot know it (no audio feed, no camera),
so its check stays "pending" with "waiting for <key>" rather than passing on a guess.
"""
from __future__ import annotations

from learn import checks as C


def _svc_status(app) -> dict:
    svc = getattr(app, "svc", None)
    if svc is None:
        return {}
    try:
        return svc.status()
    except Exception:  # noqa: BLE001 - a dead link reads as "not connected", not a 500
        return {"connected": False}


def in_keep_out(st: dict) -> bool | None:
    """Is the tool (where the person jogged it to set up) inside one of the machine's keep-out zones
    (machine settings; none by default)? Unhomed or no position = unknown."""
    box, mp = st.get("box"), st.get("mpos")
    if not box or not mp:
        return None
    for z in st.get("keep_out") or []:
        if all(z.get(a) is None or z[a][0] < mp[i] < z[a][1] for i, a in enumerate("xyz")):
            return True
    return False


def machine(st: dict) -> dict:
    out: dict = {"connected": bool(st.get("connected"))}
    if st.get("state") is not None:
        out["state"] = st["state"]
    out["homed"] = bool(st.get("homed"))
    ko = in_keep_out(st)
    if ko is not None:
        out["setup_in_keep_out"] = ko
    out["probe_configured"] = not st.get("probe_why", "No probe")  # service.probe_why: "" = configured
    wz = st.get("work_zero") or {}
    out["work_zero_set"] = bool(wz) and all(wz.get(a) is not None for a in "XYZ")
    return out


def dial(app) -> dict:
    meter = getattr(app, "meter", None)
    if meter is None or getattr(meter, "geometry", None) is None:
        return {"dial_conf": 0.0}  # no dial locked: the check fails with a reason, not pending forever
    s = meter.latest()
    conf = getattr(s, "conf", None) if s is not None else None
    return {"dial_conf": 0.0 if conf is None or conf != conf else round(float(conf), 2)}


def gauge(app) -> dict:
    g = getattr(app, "gauge", None)
    if g is None:
        return {}
    s = g.latest() if getattr(g, "n_at", None) is not None else None
    n = getattr(s, "newton", None) if s is not None else None
    return {"gauge_readable": n is not None and n == n}


NO_MIC = ("no microphone is attached to this Studio (the status bar says 'no mic'): attach one and "
          "restart Studio, or pick a test that needs no microphone")


def audio(app) -> dict:
    """The mic's level; with no microphone at all, C.MISSING names why instead of leaving the
    check waiting forever (audit 2 C16)."""
    missing = {C.MISSING: {"mic_peak": NO_MIC, "mic_clipping": NO_MIC}}
    fn = getattr(app, "audio_status", None)
    if fn is None:
        return missing
    try:
        a = fn()
    except Exception:  # noqa: BLE001
        return {}
    if not a.get("available"):
        return missing
    if a.get("peak") is None:
        return {}  # a mic, no level yet: still pending
    return {"mic_peak": float(a["peak"]), "mic_clipping": bool(a.get("clipping"))}


def observations(app, session: dict | None = None) -> dict:
    """Live values for every auto check, plus the measured values already entered in the session
    (e.g. plate_thickness_mm), each under the key its Check observes."""
    parts = (machine(_svc_status(app)), dial(app), gauge(app), audio(app))
    obs = {k: v for p in parts for k, v in p.items() if k != C.MISSING}
    missing = {k: v for p in parts for k, v in (p.get(C.MISSING) or {}).items()}
    if missing:
        obs[C.MISSING] = missing
    ctx = (session or {}).get("context") or {}
    for chk in C.ALL.values():
        if chk.kind == "measure" and ctx.get(chk.observe) is not None:
            obs[chk.observe] = ctx[chk.observe]
    return obs
