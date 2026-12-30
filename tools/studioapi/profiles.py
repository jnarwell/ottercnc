"""Machine profile files (the open format: learn/profile.py's profile.json in an envelope), the
starting templates (one per machine kind, plus any shared files shipped in studioapi/library/), and "most valuable next" Learn tests for a machine and the user's goals.

Profile file (.studio-machine.json):
    {"format": "studio-machine-profile", "version": 1, "exported": "YYYY-MM-DD",
     "profile": {id, name, kind, controller, params{...}},
     "equipment": [catalog ids], "notes": "...",
     "probe": {kind none|bitsetter|touch-plate, ...}?, "history": [profile history rows]?,
     "configuration": {model, from_id, choice, facts, read}? (studioapi/configure.py)}
A library file may also carry "configure": its model's sizes, spindles and add-ons (configure.py).
A library file also carries "connections" (how the machine links to a computer, and whether OtterCNC
can use each link) and "probing" (its maker's tool setters and touch probes), every entry sourced
(test_library_connections.py; docs/machines/CONNECTIONS.md).
Bundle file (.studio-bundle.json): {"format": "studio-machine-bundle", "version": 1, "exported",
     "machines": [profile files], "tools": [the shop's tool library]}
Importing validates the profile with learn.profile.validate_profile and never overwrites a machine:
an existing id gets -2, -3 ...
"""
from __future__ import annotations

import copy
import functools
import datetime as dt
from pathlib import Path

from learn import catalog as CAT
from learn import profile as P
from learn import programme as PG

FORMAT = "studio-machine-profile"
BUNDLE = "studio-machine-bundle"
VERSION = 1
URL_MAX_BYTES = 2_000_000
URL_TIMEOUT_S = 10.0
LIBRARY = Path(__file__).resolve().parent / "library"

# goal -> {test id: weight}: which tests most improve what the user said they want to make
GOAL_WEIGHTS: dict[str, dict[str, float]] = {
    "signs": {"travel-check": 1.0, "scale-x": 0.8, "scale-y": 0.8, "spindle-speed": 0.6, "controller-settings": 0.6},
    "aluminium": {"lost-motion-x": 1.0, "lost-motion-y": 1.0, "deflection-tool": 1.0, "chatter-map": 1.0,
                  "stiffness-x": 0.8, "stiffness-y": 0.8, "spindle-speed": 0.8, "tap-test": 0.6, "blind-matrix": 0.6},
    "steel": {"steel-ladder": 1.0, "stiffness-x": 1.0, "stiffness-y": 1.0, "chatter-map": 0.8, "deflection-tool": 0.8,
              "spindle-speed": 0.6},
    "pcb": {"scale-x": 1.0, "scale-y": 1.0, "lost-motion-x": 0.8, "lost-motion-y": 0.8, "travel-check": 0.6},
    "wood": {"spindle-speed": 1.0, "travel-check": 0.8, "tap-test": 0.6, "motion-timing": 0.6},
    "learning": {"controller-settings": 1.0, "travel-check": 0.8, "motion-timing": 0.8, "spindle-speed": 0.6},
}
GOAL_WORDS = {"signs": "signs and engraving", "aluminium": "aluminium parts", "steel": "steel", "pcb": "PCBs",
              "wood": "wood", "learning": "learning the machine"}


class ProfileFileError(ValueError):
    pass


def export_file(machine_id: str, root: Path | None, equipment: list[str] | None = None) -> dict:
    from . import configure as CF, probe as PB
    prof = P.load_profile(machine_id, root)
    conf = CF.load(machine_id, root)
    return {"format": FORMAT, "version": VERSION, "exported": dt.date.today().isoformat(),
            "profile": prof, "equipment": list(equipment or []),
            "probe": PB.get(machine_id, root), **({"configuration": conf} if conf else {}),
            "history": P.read_history(machine_id, root)[-500:],
            "notes": "Machine profile for Studio. Values marked 'measured' came from tests on this machine; "
                     "'default' values are typical for the kind, not claims about this machine."}


def export_bundle(machine_ids: list[str], root: Path | None, equipment: list[str] | None, tools: list[dict]) -> dict:
    """Every machine's profile file plus the shop's tool library, in one file."""
    return {"format": BUNDLE, "version": VERSION, "exported": dt.date.today().isoformat(),
            "machines": [export_file(m, root, equipment) for m in machine_ids], "tools": tools,
            "notes": "A Studio bundle: machine profile files (studio-machine-profile) and the tool library."}


def fetch_url(url: str) -> dict:
    """A profile or bundle file from an http(s) URL (JSON, at most URL_MAX_BYTES)."""
    import json
    import urllib.error
    import urllib.request
    from urllib.parse import urlparse
    u = urlparse(str(url or ""))
    if u.scheme not in ("http", "https") or not u.netloc:
        raise ProfileFileError("url: an http:// or https:// address of a .studio-machine.json file")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}),
                                    timeout=URL_TIMEOUT_S) as r:
            raw = r.read(URL_MAX_BYTES + 1)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ProfileFileError(f"could not download {url}: {getattr(exc, 'reason', exc)}") from exc
    if len(raw) > URL_MAX_BYTES:
        raise ProfileFileError(f"{url}: larger than {URL_MAX_BYTES // 1_000_000} MB, not a profile file")
    try:
        return json.loads(raw)
    except ValueError:
        raise ProfileFileError(f"{url} is not JSON: not an OtterCNC machine profile file") from None


def _free_id(base: str, root: Path | None) -> str:
    taken = {m["id"] for m in P.list_machines(root)}
    if base not in taken:
        return base
    for n in range(2, 1000):
        cand = f"{base[:60]}-{n}"
        if cand not in taken:
            return cand
    raise ProfileFileError("too many machines with this id")


def _same(a: dict, b: dict) -> bool:
    keys = ("name", "kind", "controller", "params")
    return all(a.get(k) == b.get(k) for k in keys)


def already_here(data, root: Path | None) -> str | None:
    """The id of a machine here whose profile is the file's (name, kind, controller and every
    parameter equal): importing the same file twice finds it instead of adding a copy."""
    if not isinstance(data, dict) or not isinstance(data.get("profile"), dict):
        return None
    want = data["profile"]
    base = str(want.get("id") or "")
    for m in P.list_machines(root):
        if m["id"] != base and not m["id"].startswith(f"{base[:60]}-"):
            continue
        try:
            have = P.load_profile(m["id"], root)
        except (OSError, ValueError, KeyError, P.ProfileError):
            continue
        if _same(have, want):
            return m["id"]
    return None


def merge_tools(path: Path, tools) -> dict:
    """A bundle's tools into this shop's library: a tool already here (same number, same tool) is
    left as it is; a new number is added as it came; a number taken by a different tool is added
    under the next free number. Returns {added: [(from, to)], same: [keys]}."""
    from intent import toollib as TL
    if tools in (None, []):
        return {"added": [], "same": []}
    if not isinstance(tools, list):
        raise ProfileFileError("bundle: tools must be a list")
    added, same = [], []
    have = {t["key"]: t for t in TL.load(path)}
    for raw in tools[:500]:
        try:
            t = {**TL.validate(raw), "machines": None}   # the other computer's machine ids mean nothing here
        except TL.ToolLibError as exc:
            raise ProfileFileError(f"bundle tool {raw.get('key') if isinstance(raw, dict) else raw!r}: {exc}") from exc
        dup = next((k for k, h in have.items() if {**h, "key": "", "machines": None} == {**t, "key": ""}), None)
        if dup:
            same.append(dup)
            continue
        key = t["key"] if t["key"] not in have else None
        new = TL.add(path, {**t, "key": key} if key else {k: v for k, v in t.items() if k != "key"})
        have = {x["key"]: x for x in new}
        added.append((t["key"], key or new[-1]["key"]))
    return {"added": added, "same": same}


def import_file(data, root: Path | None, actor: str = "user", event: str = "imported") -> dict:
    """Write an imported profile as a new machine. Returns the saved profile. event names it in the
    machine's history: "example" for a shipped preset (the page reads "Started from the stock profile")."""
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("profile"), dict):
        raise ProfileFileError(f"not an OtterCNC machine profile file (format must be {FORMAT!r})")
    if data.get("version") != VERSION:
        raise ProfileFileError(f"profile file version {data.get('version')!r} is not supported (expected {VERSION})")
    prof = copy.deepcopy(data["profile"])
    try:
        P.validate_profile(prof)
    except P.ProfileError as exc:
        raise ProfileFileError(f"profile is not valid: {exc}") from exc
    prof["id"] = _free_id(prof["id"], root)
    P.save_profile(prof, root)
    if isinstance(data.get("configuration"), dict) and isinstance(data["configuration"].get("choice"), dict):
        from . import configure as CF   # the model's size, spindle and add-ons it was set up with
        CF.save(prof["id"], data["configuration"], root)
    if isinstance(data.get("probe"), dict) and data["probe"].get("kind") not in (None, "none"):
        from . import probe as PB
        try:
            PB.put(prof["id"], data["probe"], root)
        except PB.ProbeError:
            pass  # a bad probe entry does not block the machine; it reads as "none"
    P.append_history(prof["id"], {"key": None, "before": None, "after": None, "actor": actor,
                                  "evidence": {"event": event, "from_id": data["profile"]["id"],
                                               "exported": data.get("exported")}}, root)
    return prof


# the short names people know the presets by, and the line under each on the machine grid; the
# library file keeps its long name ("Shapeoko 4 XL (Carbide 3D, stock spec)") for the profile itself
SHORT_NAMES = {
    "shapeoko-4-xl": ("Shapeoko 4 XL", "Carbide 3D"), "shapeoko-5-pro-4x4": ("Shapeoko 5 Pro", "Carbide 3D"),
    "shapeoko-3": ("Shapeoko 3", "Carbide 3D"),
    "longmill-mk2-30x30": ("LongMill MK2", "Sienci"), "onefinity-elite-journeyman": ("Onefinity Elite", "Journeyman"),
    "x-carve-pro-4x4": ("X-Carve Pro", "Inventables"), "haas-vf-2": ("Haas VF-2", "Vertical mill"),
    "tormach-1100mx": ("Tormach 1100MX", "PathPilot"), "haas-mini-mill": ("Haas Mini Mill", "Vertical mill"),
    "haas-tm": ("Haas TM-1", "Toolroom mill"),
    "onefinity-woodworker": ("Onefinity Woodworker", "Original series"),
    "genmitsu-3018-prover": ("3018-PROVer V2", "SainSmart"), "genmitsu-4040-pro": ("Genmitsu 4040-PRO", "SainSmart"),
    "nomad-3": ("Nomad 3", "Carbide 3D"),
    "x-carve-1000mm": ("X-Carve 1000", "Inventables, belt"),
    "altmill-4x4": ("AltMill 4x4", "Sienci"),
}


@functools.lru_cache(maxsize=1)
def short_for_long() -> dict[str, str]:
    """Each preset's long library name -> its short name (machines added before short names keep
    the long one in settings; they are shown by the short one)."""
    import json
    out = {}
    for key, (short, _sub) in SHORT_NAMES.items():
        try:
            out[json.loads((LIBRARY / f"{key}.json").read_text())["profile"]["name"]] = short
        except (OSError, ValueError, KeyError):
            continue
    return out


def library(root: Path | None) -> list[dict]:
    """Starting templates: profile files shipped in studioapi/library/ plus a template per machine kind."""
    out = []
    import json
    from . import configure as CF
    for f in sorted(LIBRARY.glob("*.json")) if LIBRARY.is_dir() else []:
        try:
            d = json.loads(f.read_text())
            pr = d["profile"]
            P.validate_profile(copy.deepcopy(pr))
        except (OSError, ValueError, KeyError, P.ProfileError):
            continue
        meas = sum(1 for p in pr["params"].values() if p["confidence"] == "measured")
        short, sub = SHORT_NAMES.get(f.stem, (None, None))
        cfg = CF.public(d)
        out.append({"key": f.stem, "name": pr["name"], "short": short, "sub": (cfg or {}).get("sub") or sub,
                    "model": (cfg or {}).get("model"), "configure": cfg, "kind": pr["kind"], "controller": pr["controller"],
                    "measured": meas, "params": len(pr["params"]), "source": "shared file", "file": d})
    for kind in P.KINDS:
        pr = {"id": f"my-{kind}", "name": f"Generic {kind}", "kind": kind, "controller": "",
              "params": P.template(kind)}
        out.append({"key": f"template-{kind}", "name": pr["name"], "kind": kind, "controller": "",
                    "measured": 0, "params": len(pr["params"]), "source": "template",
                    "file": {"format": FORMAT, "version": VERSION, "exported": P.TEMPLATE_DATE, "profile": pr,
                             "equipment": [], "notes": "typical values for the kind, nothing measured"}})
    return out


def create(machine_id: str, name: str, kind: str, controller: str, root: Path | None) -> dict:
    mid = _free_id(machine_id, root)
    return P.create_machine(mid, name, kind, controller, root)


def ensure_equipment(machine_id: str, owned: list[str], root: Path | None) -> None:
    known = set(CAT.EQUIPMENT)
    PG.set_equipment_owned(machine_id, [e for e in owned if e in known], root)


def share_equipment(app, owned: list[str], root: Path | None, skip: str | None = None) -> list[str]:
    """The shop's equipment is one list (settings "equipment"): written there, and to every machine's
    Learn state so each machine's tests read the same list. skip: a machine already written."""
    from . import settings as S
    known = [e for e in dict.fromkeys(owned) if e in CAT.EQUIPMENT]
    st = S.update(app, {"equipment": known})
    for m in st["machines"]:
        if m["id"] != skip:
            try:
                PG.set_equipment_owned(m["id"], known, root)
            except Exception:  # noqa: BLE001 - a machine whose profile is gone keeps no state
                pass
    return known


def next_tests(machine_id: str, goals: list[str], root: Path | None, limit: int = 6) -> dict:
    """The programme's recommendations re-ranked for the user's goals, each with why."""
    st = PG.programme_state(machine_id, root)
    owned = set(st.get("equipment_owned") or [])
    rows = []
    for r in st["recommended"]:
        t = CAT.get(r["id"])
        boost = sum(GOAL_WEIGHTS.get(g, {}).get(t.id, 0.0) for g in goals)
        for_goals = [GOAL_WORDS[g] for g in goals if GOAL_WEIGHTS.get(g, {}).get(t.id)]
        missing = [CAT.EQUIPMENT[e].label for e in t.equipment if e in CAT.EQUIPMENT and e not in owned and e not in ("computer", "network")]
        score = float(r.get("score") or 0) * (1.0 + boost)
        rows.append({"id": t.id, "title": t.title, "why": t.why, "minutes": t.minutes, "cuts_metal": t.cuts_metal,
                     "sim_ok": t.sim_ok, "measures": list(t.measures), "blocked_by": r.get("blocked_by") or [],
                     "score": round(score, 4), "for_goals": for_goals, "missing_equipment": missing,
                     "status": (st["tests"].get(t.id) or {}).get("status")})
    rows.sort(key=lambda x: (bool(x["blocked_by"]), bool(x["missing_equipment"]), -x["score"], x["id"]))
    return {"machine": machine_id, "goals": goals, "tests": rows[:limit], "coverage": st["coverage"],
            "session": st.get("session")}


def capabilities(machine_id: str, root: Path | None) -> dict:
    """What the machine can hold now: every profile value with confidence, source and age in days."""
    prof = P.load_profile(machine_id, root)
    today = dt.date.today()
    rows = []
    for k, p in prof["params"].items():
        try:
            age = (today - dt.date.fromisoformat(p["date"])).days
        except ValueError:
            age = None
        rows.append({"key": k, "value": p["value"], "unit": p["unit"], "confidence": p["confidence"],
                     "sigma": p["sigma"], "source": p["source"], "date": p["date"], "age_days": age})
    return {"id": prof["id"], "name": prof["name"], "kind": prof["kind"], "controller": prof["controller"],
            "params": rows, "coverage": P.coverage(prof)}


def record_check(machine_id: str, body: dict, root: Path | None, actor: str) -> dict:
    """A part check (measured vs nominal and vs the plan's prediction) as evidence in the machine's
    history. It changes no profile value: it is the record later fits use."""
    P.load_profile(machine_id, root)  # 404-style error if unknown
    rows = body.get("features")
    if not isinstance(rows, list) or not rows or len(rows) > 500:
        raise ProfileFileError("features: a list of measured features")
    keep = ("feature", "what", "nominal_mm", "tolerance_mm", "predicted_error_mm", "measured_mm", "error_mm", "ok")
    clean = []
    for r in rows:
        if not isinstance(r, dict) or not isinstance(r.get("measured_mm"), (int, float)):
            raise ProfileFileError("each feature needs measured_mm")
        clean.append({k: r.get(k) for k in keep})
    ev = {"event": "part-check", "job": str(body.get("job") or "")[:64], "title": str(body.get("title") or "")[:120], "features": clean}
    P.append_history(machine_id, {"key": None, "before": None, "after": None, "actor": actor, "evidence": ev}, root)
    return {"recorded": len(clean), "in_tolerance": sum(1 for r in clean if r.get("ok"))}
