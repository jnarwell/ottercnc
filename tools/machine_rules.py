"""Per-machine safety rules: keep-out zones and the home checklist, both user-defined.

No machine has a keep-out zone until its user adds one (machine settings, `rules.keep_out`,
edited through /api/machines/<id>/keep-out). Every machine starts with the generic home
checklist, editable per machine. A server that names no machine gets no zones: the homed box and
the controller's soft limits only.

A keep-out zone is a named box in machine coordinates: {name, why, x, y, z}, each axis [lo, hi]
or null (= the whole axis). A zone that spans the homed box on every axis but one and reaches one
end of that axis is a slab: it shrinks the homed box (so every box check enforces it). Any other
zone stays a box that jobs, jogs and Go to plans refuse to cross (segment_hits).

Nothing here mutates its arguments; Rules is frozen.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

GENERIC_CHECKLIST = ("Path clear", "Hand near STOP")
MAX_ZONES = 20
MAX_ITEMS = 12
INF = math.inf


class RulesError(ValueError):
    pass


@dataclass(frozen=True)
class Zone:
    name: str
    why: str
    lo: tuple[float, float, float]
    hi: tuple[float, float, float]

    def public(self) -> dict:
        out = {"name": self.name, "why": self.why}
        for i, a in enumerate("xyz"):
            out[a] = None if self.lo[i] == -INF and self.hi[i] == INF else [self.lo[i], self.hi[i]]
        return out


@dataclass(frozen=True)
class Rules:
    keep_out: tuple[Zone, ...] = ()
    home_checklist: tuple[str, ...] = GENERIC_CHECKLIST
    source: str = "generic"

    def public(self) -> dict:
        return {"keep_out": [z.public() for z in self.keep_out], "home_checklist": list(self.home_checklist),
                "source": self.source}

    def label(self) -> str:
        """Words for the homed region, e.g. 'homed box (vise closed)'."""
        if not self.keep_out:
            return "homed box"
        return "homed box (" + "; ".join(f"{z.name} closed" for z in self.keep_out) + ")"


def _zone(d, i: int) -> Zone:
    if not isinstance(d, dict):
        raise RulesError(f"keep_out[{i}]: {{name, why?, x?, y?, z?}}")
    name = d.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RulesError(f"keep_out[{i}].name: a non-empty string")
    lo, hi = [], []
    for a in "xyz":
        v = d.get(a)
        if v is None:
            lo.append(-INF), hi.append(INF)
            continue
        if (not isinstance(v, (list, tuple)) or len(v) != 2
                or not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in v)
                or v[0] >= v[1]):
            raise RulesError(f"keep_out[{i}].{a}: [lo, hi] in mm with lo < hi, or null for the whole axis")
        lo.append(float(v[0])), hi.append(float(v[1]))
    if all(x == -INF for x in lo):
        raise RulesError(f"keep_out[{i}]: give at least one axis range (a zone over everything closes the machine)")
    return Zone(name.strip()[:80], str(d.get("why") or "")[:200], tuple(lo), tuple(hi))


def parse(d) -> dict:
    """Validated {keep_out: [...], home_checklist: [...]} (for settings); RulesError if bad."""
    if not isinstance(d, dict) or set(d) - {"keep_out", "home_checklist"}:
        raise RulesError("rules: {keep_out?: [zones], home_checklist?: [strings]}")
    out = {}
    if "keep_out" in d:
        ko = d["keep_out"]
        if not isinstance(ko, list) or len(ko) > MAX_ZONES:
            raise RulesError(f"keep_out: a list of at most {MAX_ZONES} zones")
        out["keep_out"] = [_zone(z, i).public() for i, z in enumerate(ko)]
        names = [z["name"] for z in out["keep_out"]]
        if len(set(names)) != len(names):
            raise RulesError("keep_out: two zones have the same name")
    if "home_checklist" in d:
        hc = d["home_checklist"]
        if (not isinstance(hc, list) or len(hc) > MAX_ITEMS
                or not all(isinstance(s, str) and s.strip() for s in hc)):
            raise RulesError(f"home_checklist: a list of at most {MAX_ITEMS} non-empty strings")
        out["home_checklist"] = [s.strip()[:120] for s in hc]
    return out


GENERIC = Rules()


def resolve(entry_rules: dict | None) -> Rules:
    """The rules stored on a machine's settings entry (None or {}: no zones, generic checklist)."""
    d = parse(entry_rules) if entry_rules else {}
    zones = tuple(_zone(z, i) for i, z in enumerate(d.get("keep_out", [])))
    items = tuple(d["home_checklist"]) if d.get("home_checklist") else GENERIC_CHECKLIST
    if not zones and items == GENERIC_CHECKLIST:
        return GENERIC
    return Rules(zones, items, "settings")


def with_zone(entry_rules: dict | None, zone: dict) -> dict:
    """New rules dict with `zone` added, or replacing the zone of the same name."""
    cur = parse(entry_rules) if entry_rules else {}
    z = _zone(zone, 0).public()
    ko = [k for k in cur.get("keep_out", []) if k["name"] != z["name"]] + [z]
    return parse({**cur, "keep_out": ko})


def without_zone(entry_rules: dict | None, name: str) -> dict:
    cur = parse(entry_rules) if entry_rules else {}
    ko = cur.get("keep_out", [])
    rest = [k for k in ko if k["name"] != name]
    if len(rest) == len(ko):
        raise RulesError(f"no keep-out zone named {name!r}")
    return {**cur, "keep_out": rest}


def point_in(p, zones: tuple[Zone, ...]) -> Zone | None:
    """The zone the point p lies strictly inside, else None."""
    for z in zones:
        if all(z.lo[i] < p[i] < z.hi[i] for i in range(3)):
            return z
    return None


def _is_slab(z: Zone, box: dict, axis: int) -> int:
    """+1 / -1 when z closes the low / high end of `axis` across the whole box; 0 otherwise."""
    for i, a in enumerate("XYZ"):
        if i != axis and not (z.lo[i] <= box[a][0] and z.hi[i] >= box[a][1]):
            return 0
    lo, hi = box["XYZ"[axis]]
    if z.lo[axis] <= lo < z.hi[axis] < hi:
        return 1
    if lo < z.lo[axis] < hi <= z.hi[axis]:
        return -1
    return 0


def clip(box: dict, zones: tuple[Zone, ...]) -> tuple[dict, tuple[Zone, ...]]:
    """(the box with slab zones cut off, the zones that stay boxes). New dict; box unchanged."""
    out = {a: tuple(box[a]) for a in "XYZ"}
    rest = []
    for z in zones:
        for axis in range(3):
            side = _is_slab(z, out, axis)
            a = "XYZ"[axis]
            if side == 1:
                out[a] = (z.hi[axis], out[a][1])
                break
            if side == -1:
                out[a] = (out[a][0], z.lo[axis])
                break
        else:
            rest.append(z)
    return out, tuple(rest)


def segment_hits(p0, p1, zones: tuple[Zone, ...]) -> Zone | None:
    """The first zone the straight move p0 -> p1 enters (slab test), else None."""
    for z in zones:
        t0, t1 = 0.0, 1.0
        for i in range(3):
            d = p1[i] - p0[i]
            if abs(d) < 1e-12:
                if not z.lo[i] < p0[i] < z.hi[i]:
                    break
                continue
            a, b = (z.lo[i] - p0[i]) / d, (z.hi[i] - p0[i]) / d
            t0, t1 = max(t0, min(a, b)), min(t1, max(a, b))
            if t0 >= t1:
                break
        else:
            return z
    return None



class HomedBox(dict):
    """The homed box {axis: (lo, hi)} plus `closed`: {axis: words} for the ends a zone shut, and
    `zones`: the keep-out zones inside it that a move may not cross."""
    closed: dict = {}
    zones: tuple = ()


def room_along(pos, axis: int, zones: tuple[Zone, ...]) -> tuple[float, float]:
    """How far pos may move along `axis` (towards -, towards +) before entering a zone."""
    minus = plus = INF
    for z in zones:
        if not all(z.lo[i] < pos[i] < z.hi[i] for i in range(3) if i != axis):
            continue
        if z.hi[axis] <= pos[axis]:
            minus = min(minus, pos[axis] - z.hi[axis])
        elif z.lo[axis] >= pos[axis]:
            plus = min(plus, z.lo[axis] - pos[axis])
        else:
            minus = plus = 0.0
    return minus, plus


def homed(box: dict, rules: Rules) -> tuple[HomedBox, tuple[Zone, ...]]:
    """(rules applied to a raw homed box, the zones left as boxes)."""
    clipped, rest = clip(box, rules.keep_out)
    out = HomedBox(clipped)
    out.closed = {a: "; ".join(z.name for z in rules.keep_out if z not in rest
                               and (clipped[a][0] != box[a][0] or clipped[a][1] != box[a][1]))
                  for a in "XYZ" if clipped[a] != tuple(box[a])}
    out.zones = rest
    return out, rest
