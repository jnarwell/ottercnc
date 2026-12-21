"""Wire format shared by portd (server) and portd_client (proxies). See PORTD.md.

One JSON object per line over a Unix socket.
  request  {"id": n, "op": "send", "args": {...}}
  reply    {"id": n, "ok": true, "result": ..., "seq": k, "state": {...}}
           {"id": n, "ok": false, "error": {"type": "Refused", "msg": "..."}, "seq": k, "state": {...}}
  event    {"ev": "state", "seq": k, "state": {...}}      pushed when anything in it changes
`seq` orders snapshots: a client keeps the highest one it has seen.
"""
from __future__ import annotations

import math

from grbl import GrblError, Status
from policy import Limits, Policy, Refused
from safety import SafetyAbort

MAX_LINE = 64 * 1024 * 1024  # a JobPolicy carries every line of the job


class PortdError(RuntimeError):
    """Something went wrong in portd that has no better name."""


class PortdLost(SafetyAbort):
    """The connection to portd is gone. portd stops any motion this client had started."""


class NotController(SafetyAbort):
    """Another client controls the machine, or this one attached read-only."""


def error_class(name: str) -> type[Exception]:
    from jobrun import JobRefused
    from service import Busy
    known = {c.__name__: c for c in (SafetyAbort, Refused, GrblError, Busy, JobRefused, NotController,
                                     PortdError, PortdLost, ValueError, KeyError, TypeError)}
    return known.get(name, PortdError)


# ---- status
def enc_status(s: Status | None) -> dict | None:
    if s is None:
        return None
    return {"state": s.state, "mpos": list(s.mpos), "raw": s.raw, "t": s.t}


def dec_status(d: dict | None) -> Status | None:
    if d is None:
        return None
    return Status(str(d["state"]), tuple(float(v) for v in d["mpos"]), str(d["raw"]), float(d["t"]))


# ---- points and limits (validated: they come off a socket)
def _num(v, what: str) -> float:
    f = float(v)
    if not math.isfinite(f):
        raise ValueError(f"{what}: not a finite number")
    return f


def dec_point(p, what: str = "point") -> tuple[float, float, float]:
    if not isinstance(p, (list, tuple)) or len(p) != 3:
        raise ValueError(f"{what}: three numbers")
    return tuple(_num(v, what) for v in p)


def enc_limits(lim: Limits) -> dict:
    return {"max_step_mm": lim.max_step_mm, "max_excursion_mm": lim.max_excursion_mm,
            "max_feed": lim.max_feed, "axes": "".join(sorted(lim.axes)),
            "axis_feed": None if lim.axis_feed is None else list(lim.axis_feed)}


def dec_rates(v, what: str = "rates") -> tuple[float, float, float]:
    r = dec_point(v, what)
    if any(x <= 0 for x in r):
        raise ValueError(f"{what}: must be positive")
    return r


def dec_limits(d: dict) -> Limits:
    vals = {k: _num(d[k], k) for k in ("max_step_mm", "max_excursion_mm", "max_feed")}
    if any(v <= 0 for v in vals.values()):
        raise ValueError("limits must be positive")
    axes = str(d["axes"]).upper()
    if not axes or set(axes) - set("XYZ"):
        raise ValueError(f"limits axes {axes!r}")
    af = d.get("axis_feed")
    return Limits(axes=frozenset(axes), axis_feed=None if af is None else dec_rates(af, "axis_feed"), **vals)


def _offset(d) -> dict[str, float]:
    if not isinstance(d, dict) or set(d) != {"X", "Y", "Z"}:
        raise ValueError("offset: X, Y and Z")
    return {a: _num(d[a], f"offset {a}") for a in "XYZ"}


# ---- policies: what a client may put on the link. portd rebuilds them on its side.
def enc_policy(p) -> dict:
    from jobrun import JobPolicy
    if getattr(p, "remote_jog_policy", False):
        return {"kind": "jog"}
    if isinstance(p, JobPolicy):
        r = p.region
        return {"kind": "job", "lines": list(p.expected), "i": p.i, "prev": list(p.prev),
                "region": {"lo": list(r.lo), "hi": list(r.hi), "why": r.why}, "rates": list(p.rates)}
    if isinstance(p, Policy):
        return {"kind": "limits", "limits": enc_limits(p.limits), "allow_unlock": p.allow_unlock,
                "allow_home": p.allow_home, "allow_jog": p.allow_jog, "offset": dict(p.offset)}
    raise TypeError(f"cannot send a {type(p).__name__} to portd")


def dec_policy(d: dict, jog_policy: Policy, rates=None):
    """rates: portd's own speed limits (X, Y, Z mm/min). A job policy is held to the lower of
    those and the client's: a client can never raise what portd allows."""
    from jobrun import JobPolicy, Region
    kind = d.get("kind")
    if kind == "jog":
        return jog_policy
    if kind == "limits":
        return Policy(dec_limits(d["limits"]), allow_unlock=bool(d.get("allow_unlock")),
                      allow_home=bool(d.get("allow_home")), allow_jog=bool(d.get("allow_jog")),
                      offset=_offset(d.get("offset", {"X": 0, "Y": 0, "Z": 0})))
    if kind == "job":
        r = d["region"]
        region = Region(dec_point(r["lo"], "region lo"), dec_point(r["hi"], "region hi"), str(r["why"])[:200])
        lines = [str(x) for x in d["lines"]]
        want = dec_rates(d["rates"], "job rates")
        if rates is None:
            raise SafetyAbort("machine speed limits unknown: motion refused")
        pol = JobPolicy(lines, region, dec_point(d["prev"], "start"), tuple(map(min, want, rates)))
        i = int(d.get("i", 0))
        if not 0 <= i <= len(lines):
            raise ValueError("job policy position")
        pol.i = i
        return pol
    raise ValueError(f"unknown policy kind {kind!r}")


def policy_kind(p, jog_policy) -> str:
    from jobrun import JobPolicy
    if p is jog_policy:
        return "jog"
    return "job" if isinstance(p, JobPolicy) else "limits"
