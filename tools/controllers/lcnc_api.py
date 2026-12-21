"""/api/linuxcnc/* : LinuxCNC machines in Studio (agentapi.routes delegates the namespace here).

  GET  discover[?host=&port=]      bridges on the LAN (UDP broadcast + mDNS), or probe one address
  POST pair {host, port, code, name?, kind?}            person only: pair, create the machine
  GET  machines                    LinuxCNC machines + connection state
  GET  <id>/status                 connection, level, last telemetry frame, capabilities extras
  GET  <id>/describe               the bridge's machine description (from the INI)
  POST <id>/level {level}          person only: ask for watch | override | full
  POST <id>/hold | stop            anyone (stopping is always allowed at override and up)
  POST <id>/override {value} | reclaim | feed100      person only
  POST <id>/mdi {line} | run {name, text?}            person only; agents: approvals
                                   (actions linuxcnc.mdi / linuxcnc.run)
  POST <id>/record {seconds, rate_hz}                 read-only f-error recording (any level)
  POST <id>/forget                 person only: remove the link + token (profile stays)

Nothing here imports LinuxCNC: everything goes through controllers.linuxcnc (the protocol).
"""
from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path

from controllers import lcnc_discover as D
from controllers.base import LineRefused
from controllers import lcnc_machines as M
from controllers import lcnc_profile as LP
from controllers.linuxcnc import LEVELS, BridgeClient, LinuxCNCController, LinuxCNCError, Refused, check_mdi
from learn import profile as P

PERSON_ONLY = {"level", "override", "reclaim", "feed100", "mdi", "run", "forget", "jog", "home"}
AGENT_MSG = {"mdi": "agents ask through approvals: POST /api/agent/approvals {action: 'linuxcnc.mdi'}",
             "run": "agents ask through approvals: POST /api/agent/approvals {action: 'linuxcnc.run'}"}


def _root(app) -> Path | None:
    return getattr(app, "machines_root", None)


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _client(app, mid: str) -> BridgeClient:
    return M.clients(app).get(mid, _root(app))


def _ctl(app, mid: str, wait: float = 3.0) -> LinuxCNCController:
    c = _client(app, mid)
    if c.state != "up" and not c.wait_up(wait):
        raise LinuxCNCError(f"cannot reach the bridge for {mid}: {c.last_error or c.state}")
    return LinuxCNCController(c)


# ---------------------------------------------------------------- pairing -> a machine
def pair(app, host: str, port: int, code: str, name: str | None = None, kind: str | None = None,
         connect=None) -> dict:
    """Pair with a bridge, read its machine description, and add it to the Machines registry
    with a draft profile from the controller config. Returns {machine, profile_keys, warnings}."""
    root = _root(app)
    h = D.probe(host, port)
    if not h.get("ok"):
        raise M.MachineError(h.get("error", "no bridge there"))
    tls = bool(h.get("tls"))
    ans = D.pair(host, port, code, client="Studio", tls=tls)
    c = BridgeClient(host, port, ans["token"], tls=tls, fingerprint=ans.get("fingerprint"),
                     **({"connect": connect} if connect else {}))
    c.start()
    try:
        if not c.wait_up(5.0):
            raise M.MachineError(f"paired, but the bridge would not let Studio in: {c.last_error or c.state}")
        m = c.machine or {}
    finally:
        c.close()
    label = name or m.get("name") or h.get("name") or f"LinuxCNC {host}"
    kind = kind or ("lathe" if m.get("kind_hint") == "lathe" else "mill")
    mid = M.free_id(M.slug(label), root)
    ver = ((m.get("linuxcnc") or {}).get("version")) or "?"
    P.create_machine(mid, label, kind, f"LinuxCNC {ver} via studio-bridge", root, actor="user")
    M.save_token(mid, ans["token"], root)
    M.save_link(mid, {"host": host, "port": int(port), "tls": tls, "fingerprint": ans.get("fingerprint"),
                      "bridge_name": h.get("name"), "bridge_version": h.get("bridge_version"),
                      "ini": m.get("ini_path"), "added": _now(), "level": "watch"}, root)
    draft = LP.draft_params(m, P.today())
    if draft:
        P.apply_update(mid, LP.clean(draft), {"event": "paired", "from": "controller config",
                                              "ini": m.get("ini_path"), "bridge": f"{host}:{port}",
                                              "notes": {k: v["_note"] for k, v in draft.items()}}, "linuxcnc", root)
    if draft:  # the config read IS the linuxcnc-config test: record it as done, like ingest does
        from learn import programme as PG
        st = PG.load_state(mid, root)
        PG.save_state({**st, "tests": {**st["tests"], "linuxcnc-config": {
            "status": "done", "date": P.today(), "session": "pairing"}}}, root)
    return {"machine": mid, "name": label, "kind": kind, "profile_keys": sorted(draft),
            "warnings": list(m.get("warnings") or []), "deployment": (m.get("deployment") or {}).get("kind"),
            "gui": (m.get("gui") or {}).get("name"), "units": (m.get("units") or {}).get("machine")}


def _remember(app, mid: str, name: str, host: str, port: int) -> None:
    """Add the paired machine to the user's machines (studioapi settings), when this server has them."""
    try:
        from studioapi import settings as S
    except ImportError:
        return
    cur = S.load(app)
    ms = [m for m in cur["machines"] if m["id"] != mid]
    S.update(app, {"machines": ms + [{"id": mid, "name": name, "connection": {
        "kind": "linuxcnc", "host": host, "port_number": int(port)}}]})


# ---------------------------------------------------------------- reads
def machines(app) -> list[dict]:
    root = _root(app)
    out = []
    for mid in M.ids(root):
        try:
            prof = P.load_profile(mid, root)
        except P.ProfileError:
            continue
        ln = M.link(mid, root) or {}
        c = M.clients(app)._c.get(mid)
        out.append({"id": mid, "name": prof["name"], "kind": prof["kind"], "controller": prof["controller"],
                    "family": "linuxcnc", "bridge": {k: ln.get(k) for k in ("host", "port", "tls", "bridge_name")},
                    "connection": c.snapshot() if c is not None else {"state": "idle"}})
    return out


def status(app, mid: str) -> dict:
    c = _client(app, mid)
    if c.telemetry is None and c.state not in ("auth", "version"):
        c.wait_frame(timeout=1.5)
    # a frame carries only the messages new since the last one: hand the UI the recent ones Studio kept
    tel = c.telemetry and {**c.telemetry, "errors": list(c.errors)[-20:]}
    out = {"id": mid, "connection": c.snapshot(), "telemetry": tel}
    if c.machine:
        caps = LP.capabilities(c.machine, c.level, [j.get("ferror_high", 0.0) for j in (c.telemetry or {}).get("joints", [])])
        out["caps"] = {"family": caps.family, "axes": list(caps.axes), **dict(caps.extras)}
        m = c.machine
        out["machine"] = {k: m.get(k) for k in ("name", "ini_path", "units", "gui", "deployment", "mode", "linuxcnc",
                                                 "warnings", "display")}
        out["machine"]["axes"] = {a: {k: v for k, v in ax.items() if k != "joints"} | {"joints": ax["joints"]}
                                  for a, ax in m.get("axes", {}).items()}
    return out


# ---------------------------------------------------------------- learn: recording over the bridge
def learn_run(app, tasks, mid: str, mode: str, root, agent, session: dict, test) -> object:
    from learn import programme as PG
    from learn.run import RunRefused
    if mode != "real":
        raise RunRefused("LinuxCNC learn tests record the real machine (Studio only watches): use mode 'real'", 409)
    if agent:
        raise RunRefused("only a person may start the recording", 403)
    if session["phase"] != "real_run" or not session.get("approval"):
        raise RunRefused(f"the recording needs the session's approval first (phase is {session['phase']})", 409)
    if test.analysis == "loop_stiffness":
        raise RunRefused("enter each push (axis, force_N, ferror_mm from the Control panel) and submit them", 409)
    secs = float(session.get("context", {}).get("seconds", 20.0))
    if not 2.0 <= secs <= 60.0:
        raise RunRefused("seconds: 2..60", 400)
    ctl = _ctl(app, mid)

    def work(report) -> dict:
        report(0.05, "reading the machine description" if test.analysis == "linuxcnc_config"
               else f"recording {secs:.0f} s: move the machine at LinuxCNC now", secs)
        if test.analysis == "linuxcnc_config":
            result = {"machine": ctl.client.request("describe")["machine"]}
        else:
            result = {"sample": ctl.sample_ferror(secs, 200.0)}
        PG.record_run(mid, "real", {"ok": True, "run_dir": None, "error": None, "tests": []}, root)
        sess = PG.submit(mid, result, root, source=f"linuxcnc:{mid}:{test.id}:{_now()}")
        return {"ok": sess["phase"] == "review", "mode": "real", "session": sess}
    return tasks.start("learn-run", work, {"machine": mid, "test": test.id, "mode": "real", "session": session["id"],
                                           "planned_s": secs})


# ---------------------------------------------------------------- approvals for agents
def _bound_state(app, params: dict) -> dict:
    mid = params.get("machine")
    try:
        c = _client(app, str(mid))
    except (M.MachineError, P.ProfileError) as exc:
        return {"machine": mid, "error": str(exc)}
    t = c.telemetry or {}
    return {"machine": mid, "connection": c.state, "level": c.level, "epoch": t.get("epoch"),
            "state": t.get("state"), "homed": t.get("homed")}


def _ready(action: str, st: dict) -> None:
    from agentapi.approvals import ApprovalError
    if st.get("error"):
        raise ApprovalError(st["error"])
    if st.get("connection") != "up":
        raise ApprovalError(f"the bridge for {st['machine']} is {st.get('connection')}")
    if st.get("level") != "full":
        raise ApprovalError(f"{st['machine']} is at level {st.get('level')}: a person raises it to full in Control first")
    if st.get("state") != "idle" or not st.get("homed") or not all(st["homed"]):
        raise ApprovalError(f"{st['machine']} must be on, homed and idle (it is {st.get('state')})")


def _register_actions() -> None:
    try:
        from agentapi.approvals import Action, Preview, register_action
    except ImportError:
        return

    def mdi_preview(app, params: dict) -> Preview:
        line = check_mdi(str(params.get("line", "")))
        return Preview(f"LinuxCNC MDI on {params.get('machine')}: {line}", (line,), {"line": line},
                       hashlib.sha256(f"{params.get('machine')}|{line}".encode()).hexdigest())

    def mdi_exec(app, params: dict, body: dict) -> dict:
        _ctl(app, params["machine"]).send(params["line"])
        return {"ok": True}

    def run_preview(app, params: dict) -> Preview:
        text = str(params.get("text", ""))
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if not lines or len(text) > 2_000_000:
            raise ValueError("text: a G-code program (up to 2 MB)")
        return Preview(f"LinuxCNC program on {params.get('machine')}: {params.get('name')} ({len(lines)} lines)",
                       tuple(lines[:12]), {"lines": len(lines)}, hashlib.sha256(text.encode()).hexdigest(),
                       needs_confirm=True, confirm_text="the program runs in LinuxCNC: confirm: true, at the machine")

    def run_exec(app, params: dict, body: dict) -> dict:
        return _ctl(app, params["machine"]).run_program(str(params["name"]), str(params["text"]))
    schema = {"machine": "LinuxCNC machine id"}
    register_action(Action("linuxcnc.mdi", "One MDI line on a LinuxCNC machine at level full", mdi_preview, mdi_exec,
                           {**schema, "line": "G-code line"}, state=_bound_state, ready=_ready))
    register_action(Action("linuxcnc.run", "Upload and run a program on a LinuxCNC machine at level full",
                           run_preview, run_exec, {**schema, "name": "file name", "text": "G-code"},
                           state=_bound_state, ready=_ready))


_register_actions()


# ---------------------------------------------------------------- HTTP
def _post(app, mid: str, what: str, b: dict) -> tuple[int, dict]:
    root = _root(app)
    if what == "forget":
        M.clients(app).drop(mid)
        M.forget(mid, root)
        return 200, {"forgotten": mid, "note": "the profile stays; revoke the token on the bridge: studio-bridge tokens --revoke"}
    if what == "level":
        lvl = str(b.get("level", ""))
        if lvl not in LEVELS:
            return 400, {"error": f"level: one of {', '.join(LEVELS)}"}
        c = _client(app, mid)
        got = c.set_level(lvl)
        return 200, {"level": got, "requested": lvl, "ceiling": c.ceiling}
    if what == "record":
        return 200, _ctl(app, mid).sample_ferror(float(b.get("seconds", 5.0)), float(b.get("rate_hz", 100.0)))
    ctl = _ctl(app, mid)
    if what in ("hold", "stop", "feed100"):
        ctl.realtime({"hold": "feed_hold", "stop": "stop", "feed100": "feed_100"}[what])
    elif what == "override":
        ctl.feed_override(float(b["value"]))
    elif what == "reclaim":
        ctl.reclaim()
    elif what == "resume":
        ctl.realtime("cycle_start")
    elif what == "mdi":
        ctl.send(str(b.get("line", "")))
    elif what == "run":
        return 200, ctl.run_program(str(b["name"]), b.get("text"), int(b.get("start_line", 0)))
    elif what == "jog":
        ctl.jog(str(b["axis"]), float(b["distance_mm"]), float(b.get("feed_mm_min", 600)))
    elif what == "home":
        ctl.home(int(b.get("joint", -1)))
    else:
        return 404, {"error": f"no linuxcnc action {what!r}"}
    return 200, {"ok": True, "level": ctl.client.level}


def handle(app, method: str, path: str, query: dict, body, agent: str | None):
    q = {k: (v[0] if isinstance(v, list) else v) for k, v in (query or {}).items()}
    b = body if isinstance(body, dict) else {}
    parts = [p for p in path.split("/") if p][2:]
    try:
        if method == "GET":
            if parts == ["discover"]:
                if q.get("host"):
                    return 200, {"bridges": [], "probe": D.probe(q["host"], int(q.get("port") or D.DEFAULT_PORT))}
                return 200, D.discover(timeout=float(q.get("timeout") or 1.5))
            if parts == ["machines"]:
                return 200, {"machines": machines(app)}
            if len(parts) == 2 and parts[1] == "status":
                return 200, status(app, parts[0])
            if len(parts) == 2 and parts[1] == "describe":
                return 200, _ctl(app, parts[0]).client.request("describe")
            return None
        if method != "POST":
            return None
        if parts == ["pair"]:
            if agent:
                return 403, {"error": "a person pairs a machine in Studio (Add machine -> LinuxCNC)"}
            host, port = str(b["host"]), int(b.get("port") or D.DEFAULT_PORT)
            out = pair(app, host, port, str(b.get("code", "")), b.get("name"), b.get("kind"))
            _remember(app, out["machine"], out["name"], host, port)
            return 200, out
        if len(parts) == 2:
            mid, what = parts
            if agent and what in PERSON_ONLY:
                return 403, {"error": AGENT_MSG.get(what, "a person does this in Studio's Control")}
            return _post(app, mid, what, b)
        return None
    except LineRefused as exc:
        return 409, {"error": str(exc), "code": "policy"}
    except Refused as exc:
        return 409, {"error": exc.message, "code": exc.code, "hint": exc.hint}
    except (D.PairError, M.MachineError, P.ProfileError, LinuxCNCError) as exc:
        return 409, {"error": str(exc)}
    except (KeyError, ValueError, TypeError) as exc:
        msg = f"missing {exc}" if isinstance(exc, KeyError) else str(exc)
        return 400, {"error": msg}

