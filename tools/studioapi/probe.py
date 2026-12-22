"""The machine's probe entry: what probe or tool setter it has (none, a BitSetter, a touch plate),
kept beside its profile as <machines>/<id>/probe.json and carried in its profile file.

Studio does NOT probe. service.PROBE_CONFIGURED stays False and policy refuses G38, so this entry
changes no motion: it records the hardware and says plainly what enabling probing would do.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from learn import profile as P

KINDS = ("none", "bitsetter", "touch-plate", "spindle-probe", "tool-setter", "probe-and-setter")
VMC_KINDS = ("spindle-probe", "tool-setter", "probe-and-setter")  # a mill's own probing (Renishaw, Haas WIPS)
ROUTER_KINDS = ("none", "bitsetter", "touch-plate")
MILL_KINDS = ("none",) + VMC_KINDS
WHY_OFF = ("Probing is off in this version of Studio: it never sends probe moves (G38.2), whatever this entry "
           "says. Zero Z by paper or Zero in Control meanwhile.")


class ProbeError(ValueError):
    pass


def _path(machine_id: str, root: Path | None) -> Path:
    return P.machine_dir(machine_id, root) / "probe.json"


def _if_enabled(e: dict) -> str:
    if e["kind"] == "bitsetter":
        loc = e.get("location_mpos")
        at = f" at machine X{loc[0]:g} Y{loc[1]:g}" if loc else " (its X/Y position is not set yet)"
        return ("If enabled: after each tool change, probe down on the BitSetter" + at + " (bounded G38.2) "
                "to measure the new tool. A missed trip stops at the bound.")
    if e["kind"] == "touch-plate":
        th = e.get("thickness_mm")
        size = f" ({th:g} mm)" if th else " (its thickness is not set yet)"
        return ("If enabled: probe down onto the plate (bounded G38.2), then set work Z to its thickness" + size
                + ". Clip the lead to the tool first.")
    if e["kind"] in VMC_KINDS:
        what = {"spindle-probe": "spindle probe", "tool-setter": "tool setter",
                "probe-and-setter": "spindle probe and tool setter"}[e["kind"]]
        return (f"The control runs its {what} (its own probing cycles). OtterCNC sends no probe moves "
                "to this machine.")
    return "No probe or tool setter is recorded for this machine."


WHY_OFF_VMC = "OtterCNC sends no probe moves to this machine: the control runs its own probing."


def kinds_for(machine_id: str, root: Path | None) -> tuple:
    """What this machine can carry: a mill (a VMC such as a Haas) has a spindle probe and tool
    setter run by its control; a router has a BitSetter or a touch plate."""
    return MILL_KINDS if P.load_profile(machine_id, root).get("kind") == "mill" else ROUTER_KINDS


def public(e: dict, kinds: tuple = KINDS) -> dict:
    why = WHY_OFF_VMC if e["kind"] in VMC_KINDS else WHY_OFF
    return {**e, "kinds": list(kinds), "moves_enabled": False, "why_off": why, "if_enabled": _if_enabled(e)}


def get(machine_id: str, root: Path | None) -> dict:
    P.load_profile(machine_id, root)  # unknown machine -> ProfileError
    try:
        raw = json.loads(_path(machine_id, root).read_text())
        return validate(raw)
    except (FileNotFoundError, ValueError):
        return {"kind": "none"}


def _num(v, name: str, lo: float, hi: float) -> float:
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not lo < v <= hi:
        raise ProbeError(f"{name}: a number above {lo:g} and at most {hi:g}")
    return float(v)


def validate(b: dict) -> dict:
    if not isinstance(b, dict) or b.get("kind") not in KINDS:
        raise ProbeError(f"kind: one of {', '.join(KINDS)}")
    out: dict = {"kind": b["kind"]}
    if b["kind"] == "touch-plate" and b.get("thickness_mm") is not None:
        out["thickness_mm"] = _num(b["thickness_mm"], "thickness_mm", 0, 100)
    if b["kind"] == "bitsetter" and b.get("location_mpos") is not None:
        loc = b["location_mpos"]
        if not isinstance(loc, (list, tuple)) or len(loc) != 2:
            raise ProbeError("location_mpos: [x, y] in machine mm")
        out["location_mpos"] = [_num(v, "location_mpos", -5000, 5000) for v in loc]
    if b.get("notes"):
        out["notes"] = str(b["notes"])[:300]
    return out


def put(machine_id: str, b: dict, root: Path | None) -> dict:
    kinds = kinds_for(machine_id, root)  # unknown machine -> ProfileError
    e = validate(b)
    if e["kind"] not in kinds:
        raise ProbeError(f"kind: one of {', '.join(kinds)} on this machine")
    p = _path(machine_id, root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(e, indent=1) + "\n")
    return e
