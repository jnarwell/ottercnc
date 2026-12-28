"""Why a feature has no plan, in a machinist's words: one sentence per feature, no solver counts.

The sweep records the first gate each candidate failed (optimize._feature_grid, kinds.vee_grid).
A row that failed a late gate passed every earlier one, so per tool the reason that matters is the
latest gate any of its rows reached; rows refused only because a strategy does not apply (a slot or
a profile has no finish allowance) say nothing about the feature and are left out. When every tool
is stopped by its size or reach, the sentence says which tool would do (round 2, beginner B1: "bore
6.00 too small for a helix with 6.35 tool (864); reach: ... (432)").
"""
from __future__ import annotations

import re

import numpy as np

from intent.model import COLLET_CLEAR_MM

# gate order, earliest first (prefixes of the sweep's reason strings)
ORDER = ("geometry", "reach:", "pin", "pass depth over", "runout:", "finish:", "tolerance: under the machine floor",
         "chatter: step-down", "chatter: finish", "min chip: the edge", "min chip / deflection", "heat:",
         "tolerance: predicted", "tool wear")
NOT_A_REASON = ("slot: width is the tool, no finish allowance", "cut to size in one pass")
HELIX_MIN = 1.2  # optimize.geometry: a helix needs the hole at least 1.2 x the tool


def _rank(why: str) -> int:
    for i, p in enumerate(ORDER):
        if why.startswith(p):
            return i
    return 0  # geometry refusals carry the tool or kind first ("201: ...", "bore 6.00 ...")


def _mm(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def _words(why: str, tool, f, mat_label: str) -> str:
    # a catalog key is digits ("201" -> T201); a Haas's tools are already T<n> ("T5", not "TT5")
    t = (f"T{tool.key}" if str(tool.key).isdigit() else str(tool.key)) if tool is not None else "the tool"
    d = f"{round(tool.dia, 2):g} mm" if tool is not None else ""
    m = re.match(r"bore ([\d.]+) too small for a helix", why)
    if m:
        return f"{t} ({d}) is too wide to cut a {_mm(float(m.group(1)))} mm hole"
    m = re.match(r"reach: ([\d.]+) mm deep is past T\S+ reach of ([\d.]+) mm", why)
    if m:
        deep, reach = float(m.group(1)), float(m.group(2))
        st = getattr(tool, "stickout_mm", None) if tool is not None else None
        if st and tool.flute_len >= deep - 1e-9:  # the flutes are long enough: it is set too short
            need = deep + COLLET_CLEAR_MM
            return (f"{t} is {_mm(st)} mm out of the collet, so it reaches {_mm(reach)} mm and this is "
                    f"{_mm(deep)} mm deep: set it at least {_mm(need)} mm out (Machines > Tools and gauges)")
        return f"{t} reaches {_mm(reach)} mm, and this is {_mm(deep)} mm deep"
    if "narrower than the" in why:
        if "(text:" in why:
            return f"{t} ({d}) is wider than every stroke of the letters: make the text an engrave or vcarve feature"
        return f"{t} ({d}) is wider than every part of it"
    m = re.search(r"leaves (\d+)% of the pocket uncut", why)
    if m:
        return f"{t} ({d}) is too big for its corners: it would leave {m.group(1)} % uncut"
    if why.startswith("tabs: the ramp"):
        return "there is no room between its tabs for the tool to ramp in: use fewer or narrower tabs"
    if why.startswith("slot of zero length"):
        return "the slot's start and end are the same point: give it a length"
    if "would merge" in why:
        return f"{t} ({d}) is too wide for letters this small: use a V-bit or a smaller end mill"
    if why.startswith("nothing to"):
        return "there is nothing to cut"
    if why.startswith("tolerance: under the machine floor"):
        m = re.search(r"\+/-([\d.]+) mm", why)
        floor = f" (about ±{float(m.group(1)):.3f} mm)" if m else ""
        return f"±{f.intent.tolerance_mm:g} mm is tighter than this machine holds{floor}"
    if why.startswith(("tolerance: predicted", "min chip / deflection")):
        return f"{t} bends more under the cut than ±{f.intent.tolerance_mm:g} mm allows"
    if why.startswith("chatter"):
        return f"{t} chatters at every depth of cut tried"
    if why.startswith("min chip"):
        return f"{t} would rub instead of cut at every speed this machine has"
    if why.startswith("heat:"):
        m = re.search(r"over ([\d.]+) m/min", why)
        lim = f" ({float(m.group(1)):.0f} m/min)" if m else ""
        return f"{t} would run too fast for {mat_label}{lim} even at the slowest spindle speed"
    if why.startswith("tool wear"):
        return f"{t} would wear past this feature's allowance"
    if why.startswith("runout:") or why.startswith("finish:"):
        return f"{t}: {why.split(':', 1)[1].strip()}"
    if why.startswith("pass depth over"):
        return f"{t} is held to its library depth per pass"
    if why.startswith("pin"):
        return f"the choices you fixed on this feature cannot be met ({why})"
    return why


def _need(f, raw: dict) -> str | None:
    """The tool that would do, when only size and reach stop every tool."""
    depth = f.depth
    too_big = any(("too small for a helix" in w or "narrower than the" in w or "of the pocket uncut" in w)
                  for w in raw.values())
    too_short = any(w.startswith("reach:") for w in raw.values())
    flute = f" with at least {_mm(depth)} mm of flute" if too_short else ""
    if f.kind == "bore" and too_big:
        dmax = f.geometry["dia"] / HELIX_MIN
        eg = " (a 1/8 in end mill with 1/2 in flutes does)" if dmax >= 3.175 and depth <= 12.7 - 1e-9 else ""
        return f"Add a flat end mill no wider than {_mm(dmax)} mm{flute} to Tools and gauges{eg}."
    if too_big:
        smallest = min((float(m.group(1)) for w in raw.values() if (m := re.search(r"the ([\d.]+) mm tool", w))),
                       default=None)
        under = f" smaller than {round(smallest, 2):g} mm" if smallest else " smaller than the ones you have"
        return f"Add a flat end mill{under}{flute} to Tools and gauges."
    return f"Add a flat end mill{flute} to Tools and gauges."


def explain(f, spec, g: dict, mill: bool = False) -> dict:
    """{"text": one plain sentence, "tools": {tool: reason}, "add": the tool to add or None}.
    mill: a T number is a pocket in its changer, so a library cutter ("201") is named by its size."""
    from cam.tools import TOOLS
    mat_label = spec.material.label or spec.material.key
    whys = np.asarray(g["why"], dtype=object)
    tools = np.asarray(g["tool"], dtype=object)
    per: dict[str, str] = {}
    raw: dict[str, str] = {}
    for tk in dict.fromkeys(str(t) for t in tools.tolist()):
        mine = [str(w) for w in whys[(tools == tk) & ~np.asarray(g["ok"], bool)].tolist()]
        mine = [w for w in mine if w and not any(n in w for n in NOT_A_REASON)]
        if not mine:
            continue
        best = max(mine, key=_rank)
        raw[tk] = best
        per[tk] = _words(best, TOOLS.get(tk), f, mat_label)
    if not per:
        return {"text": "no tool in the job can cut it", "tools": {}, "add": None}
    text_out = _joined(per)
    if mill:
        for tk in per:
            if tk.isdigit() and tk in TOOLS:
                size = f"the {round(TOOLS[tk].dia, 2):g} mm cutter"
                fix = lambda s, tk=tk, size=size: re.sub(rf"\bT{tk}\b(?: \([\d.]+ mm\))?", size, s)  # noqa: E731
                text_out, per = fix(text_out), {k: fix(v) for k, v in per.items()}
        text_out = text_out[:1].upper() + text_out[1:]
    # only size and reach stop every tool, and no tool merely sits too short in its collet: say what to add
    text = any("(text:" in w for w in raw.values())
    sized = not text and all(w.startswith("reach:") or "too small for a helix" in w or "narrower than the" in w
                or "of the pocket uncut" in w for w in raw.values())
    set_short = any("out of the collet, so it reaches" in v for v in per.values())
    add = _need(f, raw) if sized and not set_short and f.kind in ("bore", "pocket", "profile", "slot") else None
    return {"text": text_out, "tools": per, "add": add}


def _joined(per: dict) -> str:
    """The per-tool sentences as one: tools refused for the same reason are named together
    ("T102 (3.17 mm) and T201 (6.35 mm) are too wide to cut a 2 mm hole"), so the reason is said once."""
    groups: dict[str, list[str]] = {}
    for tk, sent in per.items():
        m = re.match(r"(T\S+ \([\d.]+ mm\)) is (.*)$", sent)
        key, who = (m.group(2), m.group(1)) if m else (sent, None)
        groups.setdefault(key, []).append(who)
    out = []
    for rest, who in groups.items():
        names = [w for w in who if w]
        if len(names) < 2:
            out.append(f"{names[0]} is {rest}" if names else rest)
        else:
            out.append(f"{', '.join(names[:-1])} and {names[-1]} are {rest}")
    return "; ".join(out)
