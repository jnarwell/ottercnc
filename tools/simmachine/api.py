"""The server side of picking a simulated machine (a --sim gserve only).

  GET  /api/sim/machines          every preset the simulator can be built as: id, name, kind,
                                  controller family and how it is simulated (builtin, a
                                  controllers/sim_<family>.py, or "stand-in": the family has no
                                  simulator yet and the motion runs on SimGrbl), the 3D model id,
                                  tool changer / rotary, the add-ons (sim.options), whether the
                                  preset has a sim block yet; plus the current machine's id
  GET  /api/sim/machine           the machine being simulated: spec, layout, tool changer and
                                  rotary state, how its controller is simulated (controller_sim,
                                  stand_in and why, the network control beside it), error terms with
                                  their sources (errors), terms with no source (missing), what the
                                  machine's own sim block says it could not find (declared_missing),
                                  its controller simulator's assumptions, and sim.errors entries the
                                  motion model has no term for (unmodelled)
  POST /api/sim/machine {id, options?: [names]} or {preset: library key, config?: {size}}
                                  (the setup grid's answer; machine_for picks the size's machine).
                                  gserve remembers it in Studio's settings (sim_machine): a bare
                                  --sim starts as it next time
                                  rebuild the simulator as that machine, in place: the controller,
                                  the instruments, the travel box, the camera's picture, saved
                                  positions (sim-<id>), the twin's machine and the simulated Haas
                                  control for a haas_ngc machine. Refused while connected or while a
                                  test or job runs (disconnect first: the board would "reset")
  POST /api/sim/tool {tool}       the tool changer changes to that pocket (takes its change time)

All of it 404s on a server that is not a simulator.
"""
from __future__ import annotations

import time
from pathlib import Path

from simmachine import build, controllers, spec as S

ROUTES_GET = ("/api/sim/machines", "/api/sim/machine")
ROUTES_POST = ("/api/sim/machine", "/api/sim/tool")


def attach(app, bench) -> None:
    """Called by gserve.start() on a --sim server: hold the bench so it can be swapped, and point
    the twin's machine description and model file at it."""
    app.sim_holder = getattr(app, "sim_holder", None) or {"bench": bench}
    app.sim_holder["bench"] = bench
    _describe(app, bench)


def _describe(app, bench) -> None:
    sid = getattr(app, "sim_id", None)
    app.sim_machine = None if not sid else {**bench.machine.public(), "home": "back-right-top"}
    twin = getattr(app, "twin", None)
    if twin is not None and sid:
        d = Path(app.runs).parent / "models"  # sim-runs/models/<id>.json: what the twin times previews with
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{sid}.json"
        bench.params.save(path)
        twin.model_path = path


def listing(app=None) -> dict:
    cur = getattr(app, "sim_id", None) if app is not None else None
    out = []
    for p in S.presets():
        try:
            sp = S.spec_for(p["id"])
        except S.SpecError as exc:
            out.append({**p, "simulatable": False, "why": str(exc)})
            continue
        d = controllers.describe(sp)
        out.append({"id": p["id"], "name": sp.name, "kind": sp.kind, "file": p["file"], "family": sp.family,
                    "controller": sp.controller_text, "controller_sim": d["controller_sim"],
                    "stand_in": d["stand_in"], "simulator": d["simulator"], "network": d["network"],
                    "model3d": sp.model3d, "travel": sp.travel,
                    "drive": {k: v for k, v in sp.drive.items() if k != "notes"},
                    "tool_changer": sp.tool_changer, "rotary": sp.rotary, "options": sorted(S.sim_options(p["id"])),
                    "has_sim_block": not any(n.startswith("controller family") for n in sp.notes),
                    "fitted": sp.fitted, "simulatable": True})
    return {"machines": out, "current": cur or S.DEFAULT_ID, "default": S.DEFAULT_ID}


def current(app) -> dict:
    b = app.sim_bench
    g = b.grbl
    m = b.machine
    d = controllers.describe(m) if m is not None else {}
    return {"id": getattr(app, "sim_id", None) or S.DEFAULT_ID, "machine": m.public() if m else None,
            "controller_sim": getattr(b, "controller_how", None), "stand_in": d.get("stand_in", False),
            "stand_in_why": d.get("stand_in_why"), "simulator": d.get("simulator"),
            "network": getattr(app, "sim_network", None), "layout": _jsonable(getattr(b, "layout", None)),
            "hint": b.hint(), "tooling": g.tooling_state() if hasattr(g, "tooling_state") else None,
            "errors": getattr(b, "provenance", []), "missing": getattr(b, "missing", []),
            "declared_missing": list(m.declared_missing) if m else [],
            "assumptions": dict(m.assumptions) if m else {}, "unmodelled": list(m.unmodelled) if m else []}


def start_network(app, bench, argv: list[str] | None = None) -> str:
    """Start the machine's own control on the network (the Haas control, the LinuxCNC bridge), if its
    family has one; stop the one running for the previous machine. Returns a label for the console."""
    stop_network(app)
    srv, info = controllers.start_network(bench.machine, argv)
    if srv is None:
        return ""
    if bench.machine.family == "haas_ngc":
        app.haas_sim, app.sim_network = srv, info
        return (f"; simulated Haas: MTConnect 127.0.0.1:{info['mtconnect_port']}, MDC 127.0.0.1:{info['mdc_port']}")
    app.sim_network_server, app.sim_network = srv, info
    pairing = f" (pairing code {info['pairing_code']})" if info.get("pairing_code") else ""  # bbctrl has no pairing
    return f"; simulated control {info['module']} on {info['host']}:{info['port']}{pairing}"


def stop_network(app) -> None:
    for attr in ("haas_sim", "sim_network_server"):
        srv = getattr(app, attr, None)
        if srv is not None:
            srv.close()
            setattr(app, attr, None)
    app.sim_network = None


def _jsonable(x):
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    return x


def switch(app, mid: str, options: list[str] | None = None) -> dict:
    svc = app.svc
    if getattr(svc, "remote", False):
        raise ValueError("this simulator runs in portd: restart gserve with --sim <id> to change machine")
    if svc.link is not None:
        raise ValueError("disconnect first: changing the simulated machine is a new board")
    th = getattr(app, "_suite_thread", None)
    if (th is not None and th.is_alive()) or app.ex.state.get("running") or app.jobs.running():
        raise ValueError("a test or a job is running")
    sim_id = None if mid in (None, "", S.DEFAULT_ID) and not options else mid
    new = build.bench_for(sim_id, realistic=getattr(app.sim_bench.grbl, "drives", None) is not None, options=options)
    build.apply_process(new)
    old = app.sim_bench
    app.sim_holder["bench"] = new
    app.sim_bench = new
    app.sim_id = sim_id
    if hasattr(app.cam, "render"):
        app.cam.render = new.render  # the same simulated camera now shows the new bench
    new.feed = app.cam
    import gserve
    from positions import Positions
    path, pm = gserve.sim_positions(sim_id)
    app.twin.positions = Positions(path, machine=pm)
    _describe(app, new)
    if sim_id is None:
        app.twin.model_path = __import__("twin").MODEL_PATH
    start_network(app, new)
    svc.note(f"SIM: the simulator is now {new.machine.name} ({new.machine.family}, {new.controller_how}); was "
             f"{old.machine.name if old.machine else 'the Shapeoko 4 XL bench'}")
    return {**current(app), "switched_at": time.time()}


def machine_for(key: str, config: dict) -> str:
    """The simulator machine id for a library preset and its configuration: the chosen size's own
    machine (configure option "id", e.g. shapeoko-5-pro-2x2), else the preset's."""
    for f in S._files():
        d = S._load(f)
        pid = (d.get("profile") or {}).get("id") or f.stem
        if f.stem != key and pid != key:
            continue
        size = (config or {}).get("size")
        for ax in (d.get("configure") or {}).get("axes") or []:
            if ax.get("key") == "size":
                for o in ax.get("options") or []:
                    if o.get("value") == size and o.get("id"):
                        return o["id"]
        return pid
    raise ValueError(f"no simulator machine for {key!r}")


def get(app, path: str):
    """(code, body) for a GET this module answers, else None."""
    if path not in ROUTES_GET:
        return None
    if getattr(app, "sim_bench", None) is None:
        return 404, {"error": "simulator only"}
    return (200, listing(app)) if path == "/api/sim/machines" else (200, current(app))


def post(app, path: str, body: dict):
    if path not in ROUTES_POST:
        return None
    if getattr(app, "sim_bench", None) is None:
        return 404, {"error": "simulator only"}
    try:
        if path == "/api/sim/machine":
            if body.get("preset") and not body.get("id"):   # the setup grid's answer: a library key and its size
                body = {**body, "id": machine_for(str(body["preset"]), body.get("config") or {})}
            opts = body.get("options") or []
            if not isinstance(opts, list):
                raise ValueError("options: a list of names")
            out = switch(app, str(body.get("id") or ""), [str(o) for o in opts])
            remember = getattr(app, "remember_sim", None)   # gserve: the next bare --sim starts as this machine
            if callable(remember):
                remember(app.sim_id, [str(o) for o in opts])
            return 200, out
        g = app.sim_bench.grbl
        if not hasattr(g, "tool_change"):
            raise ValueError("this simulated machine has no tool changer")
        return 200, g.tool_change(int(body.get("tool")))
    except (ValueError, TypeError, S.SpecError) as exc:
        return 409, {"error": str(exc)}
