"""The user's Studio settings: first-run answers, their machines and how each connects, equipment on
hand, the AI assistant switch and its pairing token, recent jobs. One set per install:

    <data root>/studio-data/settings.json   everything that belongs to the person (setup answers,
                                            equipment, tools, the assistant), and the real side's
                                            machines and jobs
    <data root>/sim-runs/studio/settings.json   the simulator's machines and jobs only (SIDE_KEYS)
    <data root> = STUDIO_DATA_ROOT (the packaged app's Application Support folder), else the repo;
    read at each call, so the app never writes inside its own bundle.
    STUDIO_SETTINGS=<path> overrides both (tests).

Every function returns a new dict; nothing here mutates its argument.
"""
from __future__ import annotations

import copy
import json
import os
import secrets
import tempfile
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
VERSION = 1
GOALS = ("signs", "aluminium", "steel", "pcb", "wood", "learning")
CONNECTIONS = ("this-server", "serial", "linuxcnc", "haas", "profile-only")
MAX_MACHINES = 50
MAX_RECENT = 24
MAX_OPEN_JOBS = 40  # studio/js/tabmodel.js MAX_OPEN
_LOCK = threading.Lock()

DEFAULTS = {
    "version": VERSION,
    "first_run_done": False,
    "goals": [],
    "machines": [],          # [{id (learn profile id), name, connection: {kind, port?, host?, firmware?}}]
    "active_machine": None,  # the machine Control drives
    "equipment": [],         # learn catalog equipment ids the user has
    "tools": [],             # tool-library keys the user owns
    # follow: the page goes where the assistant works (the corner tag's Follow, remembered)
    "assistant": {"enabled": False, "require_token": True, "token": None, "follow": True},
    "recent_jobs": [],       # [{name, title}]
    "open_jobs": [],         # tab order of open job documents (names)
    "units": "mm",           # lengths shown in the job: "mm" or "in" (stored values are always mm)
    "operator": "",          # the name Learn records with each confirmation (kept across restarts)
    "material": None,        # the material cut most (a materials key such as "6061"): new jobs start on it
    # the machine the simulator is built as ({id: preset id, options: [names]}, POST /api/sim/machine);
    # None: the Shapeoko 4 XL bench. A bare --sim starts as it; --sim <id> overrides it
    "sim_machine": None,
}


class SettingsError(ValueError):
    pass


# Per install (one set, whichever machine the app runs): the setup answers, equipment, tools and
# the AI assistant. Per machine side (the simulator keeps its own profiles and job documents in
# sim-runs/): the machine list and the jobs, which name things that exist only on that side.
SIDE_KEYS = ("machines", "active_machine", "open_jobs", "recent_jobs")


def path_for(app) -> Path:
    """The install's settings file (and, on a real machine, its machines and jobs too)."""
    env = os.environ.get("STUDIO_SETTINGS")
    if env:
        return Path(env).expanduser()
    root = getattr(app, "data_root", None)
    if root:
        return Path(root) / "studio" / "settings.json"
    import dataroot
    return dataroot.data_root(REPO) / "studio-data" / "settings.json"


def sim_file(app) -> Path | None:
    """The simulator's own file (None when a test keeps everything in one file)."""
    if os.environ.get("STUDIO_SETTINGS") or getattr(app, "data_root", None):
        return None
    import dataroot
    return dataroot.data_root(REPO) / "sim-runs" / "studio" / "settings.json"


def side_path_for(app) -> Path:
    """Where this side's machines and jobs are kept: the simulator's own file under sim-runs/,
    else the install file."""
    from agentapi import simjobs
    sim = sim_file(app)
    return sim if sim is not None and app is not None and simjobs.is_sim(app) else path_for(app)


def _read(p: Path) -> dict:
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load(app) -> dict:
    main, side_p, sim_p = path_for(app), side_path_for(app), sim_file(app)
    data = _read(main)
    if sim_p is not None:
        sim = _read(sim_p)
        # before one set per install, the simulator kept everything in its own file: its
        # answers stand until the install file has its own
        data = {**{k: v for k, v in sim.items() if k not in SIDE_KEYS},
                **{k: v for k, v in data.items() if k not in SIDE_KEYS},
                **({k: sim[k] for k in SIDE_KEYS if k in sim} if side_p == sim_p
                   else {k: data[k] for k in SIDE_KEYS if k in data})}
    out = copy.deepcopy(DEFAULTS)
    for k in DEFAULTS:
        if k in data:
            out[k] = data[k]
    out["assistant"] = {**DEFAULTS["assistant"], **(data.get("assistant") or {})}
    root = getattr(app, "machines_root", None)
    # a Haas carries family "haas"; any other machine's entry is left exactly as saved
    out["machines"] = [{**{k: v for k, v in m.items() if k != "family"},
                        **({"family": f} if (f := family(m.get("id"), root)) else {}),
                        **({"name": short_name(m["name"])} if isinstance(m.get("name"), str) else {})}
                       for m in out["machines"] if isinstance(m, dict)]
    return out


def short_name(name: str) -> str:
    """A preset added before short names ("Shapeoko 4 XL (Carbide 3D, stock spec)") is called by its
    short name ("Shapeoko 4 XL"), as everywhere else; any name a person typed is left as it is."""
    from .profiles import short_for_long
    return short_for_long().get(name, name)


def family(mid, root) -> str | None:
    """What kind of machine this is, from its profile, connected or not: "haas" for a profile whose
    controller is a Haas control (a library preset reads "Haas control", a connected one "Haas NGC ...").
    Read on every load, never taken from the page (_machine drops it)."""
    try:
        from learn import profile as LP
        prof = json.loads((LP.machine_dir(str(mid), root) / "profile.json").read_text())
    except (OSError, ValueError, TypeError):
        return None
    return "haas" if str(prof.get("controller") or "").lower().startswith("haas") else None


def _write_file(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=p.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(data, indent=1) + "\n")
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _write(app, data: dict) -> None:
    main, side_p = path_for(app), side_path_for(app)
    if side_p == main:  # a real machine (or a test's one file): everything in one file
        _write_file(main, data)
        return
    old = _read(main)
    _write_file(main, {**{k: old[k] for k in SIDE_KEYS if k in old},
                       **{k: v for k, v in data.items() if k not in SIDE_KEYS}})
    _write_file(side_p, {"version": VERSION, **{k: data[k] for k in SIDE_KEYS if k in data}})


def _str_list(v, name: str, allowed=None, limit: int = 200) -> list[str]:
    if not isinstance(v, list) or not all(isinstance(x, str) and 0 < len(x) <= 80 for x in v):
        raise SettingsError(f"{name}: a list of short strings")
    if len(v) > limit:
        raise SettingsError(f"{name}: at most {limit} (got {len(v)})")
    if allowed is not None:
        bad = [x for x in v if x not in allowed]
        if bad:
            raise SettingsError(f"{name}: unknown {', '.join(bad)} (one of {', '.join(allowed)})")
    return list(dict.fromkeys(v))


def _machine(m) -> dict:
    if not isinstance(m, dict):
        raise SettingsError("machines: each entry is {id, name, connection}")
    mid = m.get("id")
    from learn.profile import ID_RE
    if not isinstance(mid, str) or not ID_RE.match(mid):
        raise SettingsError(f"machine id {mid!r}: lowercase letters, digits and '-'")
    conn = m.get("connection") or {"kind": "profile-only"}
    if not isinstance(conn, dict) or conn.get("kind") not in CONNECTIONS:
        raise SettingsError(f"machine {mid}: connection.kind one of {', '.join(CONNECTIONS)}")
    keep = {k: str(conn[k])[:200] for k in ("port", "host", "firmware", "label", "sim") if conn.get(k) is not None}
    if "port_number" in conn:
        n = conn["port_number"]
        if not isinstance(n, int) or not 0 < n < 65536:
            raise SettingsError(f"machine {mid}: port_number 1..65535")
        keep["port_number"] = n
    out = {"id": mid, "name": str(m.get("name") or mid)[:120], "connection": {"kind": conn["kind"], **keep}}
    if m.get("rules") is not None:  # keep-out zones + home checklist (machine_rules)
        import machine_rules
        try:
            out["rules"] = machine_rules.parse(m["rules"])
        except machine_rules.RulesError as exc:
            raise SettingsError(f"machine {mid}: {exc}") from None
    return out


def validate_patch(patch) -> dict:
    """The patch with every field checked; unknown fields refused."""
    if not isinstance(patch, dict):
        raise SettingsError("body: {field: value, ...}")
    out = {}
    for k, v in patch.items():
        if k == "first_run_done":
            if not isinstance(v, bool):
                raise SettingsError("first_run_done: true or false")
            out[k] = v
        elif k == "goals":
            out[k] = _str_list(v, "goals", GOALS)
        elif k in ("equipment", "tools"):
            out[k] = _str_list(v, k)
        elif k == "open_jobs":
            out[k] = _str_list(v, k, limit=MAX_OPEN_JOBS)
        elif k == "machines":
            if not isinstance(v, list) or len(v) > MAX_MACHINES:
                raise SettingsError(f"machines: a list of at most {MAX_MACHINES}")
            ms = [_machine(m) for m in v]
            ids = [m["id"] for m in ms]
            if len(set(ids)) != len(ids):
                raise SettingsError("machines: an id appears twice")
            out[k] = ms
        elif k == "units":
            if v not in ("mm", "in"):
                raise SettingsError("units: \"mm\" or \"in\"")
            out[k] = v
        elif k == "active_machine":
            if v is not None and not isinstance(v, str):
                raise SettingsError("active_machine: a machine id or null")
            out[k] = v
        elif k == "recent_jobs":
            if not isinstance(v, list) or not all(isinstance(x, dict) and isinstance(x.get("name"), str) for x in v):
                raise SettingsError("recent_jobs: [{name, title}]")
            out[k] = [{"name": x["name"][:64], "title": str(x.get("title") or x["name"])[:120]} for x in v][:MAX_RECENT]
        elif k == "material":
            if v is not None and (not isinstance(v, str) or not 0 < len(v) <= 40):
                raise SettingsError("material: a materials key such as \"6061\", or null")
            out[k] = v
        elif k == "sim_machine":
            if v is not None:
                from learn.profile import ID_RE
                if (not isinstance(v, dict) or set(v) - {"id", "options"} or not isinstance(v.get("id"), str)
                        or not ID_RE.match(v["id"])):
                    raise SettingsError("sim_machine: {id: a preset id, options?: [names]}, or null")
                v = {"id": v["id"], "options": _str_list(v.get("options") or [], "sim_machine.options", limit=8)}
            out[k] = v
        elif k == "operator":
            if not isinstance(v, str) or len(v.strip()) > 60:
                raise SettingsError("operator: a name, at most 60 characters")
            out[k] = v.strip()
        elif k == "assistant":
            if not isinstance(v, dict) or set(v) - {"enabled", "require_token", "follow"}:
                raise SettingsError("assistant: {enabled?, require_token?, follow?} (the token is made by the server)")
            for f in ("enabled", "require_token", "follow"):
                if f in v and not isinstance(v[f], bool):
                    raise SettingsError(f"assistant.{f}: true or false")
            out[k] = v
        else:
            raise SettingsError(f"unknown setting {k!r}")
    return out


def update(app, patch) -> dict:
    p = validate_patch(patch)
    with _LOCK:
        cur = load(app)
        nxt = {**cur, **{k: v for k, v in p.items() if k != "assistant"}}
        if "assistant" in p:
            a = {**cur["assistant"], **p["assistant"]}
            if a["enabled"] and not a.get("token"):
                a["token"] = secrets.token_urlsafe(18)
            nxt["assistant"] = a
        if nxt["active_machine"] and nxt["active_machine"] not in [m["id"] for m in nxt["machines"]]:
            nxt["active_machine"] = nxt["machines"][0]["id"] if nxt["machines"] else None
        if not nxt["active_machine"] and nxt["machines"]:
            nxt["active_machine"] = nxt["machines"][0]["id"]
        _write(app, nxt)
        return nxt


def new_token(app) -> dict:
    with _LOCK:
        cur = load(app)
        cur["assistant"] = {**cur["assistant"], "token": secrets.token_urlsafe(18)}
        _write(app, cur)
        return cur


def ensure_token(app) -> dict:
    """The settings, with a pairing token made if there is none yet."""
    with _LOCK:
        cur = load(app)
        if cur["assistant"].get("token"):
            return cur
        cur["assistant"] = {**cur["assistant"], "token": secrets.token_urlsafe(18)}
        _write(app, cur)
        return cur


def public(s: dict) -> dict:
    """What the page gets: everything (the page is the person at this computer)."""
    return copy.deepcopy(s)


def default_machine(app) -> str | None:
    """The machine a request means when it names none: the one Control drives, else the user's
    first, else the Learn registry's selection. Never a hard-coded id."""
    try:
        st = load(app)
    except Exception:  # noqa: BLE001 - unreadable settings: fall through to the registry
        st = {"active_machine": None, "machines": []}
    if st.get("active_machine"):
        return st["active_machine"]
    if st.get("machines"):
        return st["machines"][0]["id"]
    from learn import profile as P
    return P.selected_machine(getattr(app, "machines_root", None))


def machine_rules(app):
    """Keep-out zones and home checklist of the machine this server drives (machine_rules.Rules):
    the active machine, else the first. No machine named, or none stored: no zones, the generic
    checklist. Stored rules that do not validate raise machine_rules.RulesError (homing refuses)."""
    import machine_rules as MR
    st = load(app)
    ms = {m["id"]: m for m in st.get("machines") or []}
    mid = st.get("active_machine") or (st["machines"][0]["id"] if st.get("machines") else None)
    return MR.resolve((ms.get(mid) or {}).get("rules"))


def machine_entry_rules(app, mid: str) -> dict:
    """The stored rules dict of machine `mid` ({} when it has none or is not stored)."""
    for m in load(app).get("machines") or []:
        if m["id"] == mid:
            return dict(m.get("rules") or {})
    return {}


def set_machine_rules(app, mid: str, rules: dict) -> dict:
    """Store `rules` on machine `mid` (added as a profile-only machine when not yet stored).
    Returns the new settings."""
    import machine_rules as MR
    try:
        clean = MR.parse(rules)
    except MR.RulesError as exc:
        raise SettingsError(str(exc)) from None
    cur = load(app)
    ms = list(cur.get("machines") or [])
    if not any(m["id"] == mid for m in ms):
        ms.append({"id": mid, "name": mid, "connection": {"kind": "profile-only"}})
    nxt = [{**m, "rules": clean} if m["id"] == mid else m for m in ms]
    return update(app, {"machines": nxt})
