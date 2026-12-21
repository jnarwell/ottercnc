"""Studio from the shell, for people and agents:  uv run python -m agentapi <cmd> [--json]

  status                         machine, job, pending approvals
  watch [--interval s] [--count n]   follow the fast state
  machines | positions | jobs | demos | sessions | approvals [--status pending]
  load <job_id>                  load a job (no motion)
  check                          the loaded job's pre-check (air / real / real_comp)
  plan move --x .. --y .. --z .. [--frame work] | plan demo <id> [--param k=v ...]
  simulate [job_id] [--mode air|real] [--speed 10] [--max-lines n] [--no-wait]
  request-run <action> ...       create an approval and wait for a person to decide:
      job --mode air|real [--comp|--no-comp] [--gov]
      move --x .. --y .. --z .. [--frame work] | demo <id> [--param k=v]
      jog --axis X --dist 1 [--feed 600] | home | unlock | continue | resume
  snapshot --out file.jpg        the camera's current frame (as the page shows it)
  learn <path> [--post JSON] | intent <path> [--post JSON]   (see learn --help, intent --help)
  guide | draft | step | gcode | part-check | machine page|export | mdi   (agentapi/cli_studio.py)

Global: --url (default $STUDIO_URL or http://localhost:8765), --agent NAME ($STUDIO_AGENT),
--json (machine-readable output). Nothing here moves the machine without a person approving it
in Studio. Exit codes: 0 ok, 1 error/refused, 2 approval denied/expired/stale/failed.
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from .client import DEFAULT_URL, Client, Reply, StudioError, target_note

OK, ERR, DECLINED = 0, 1, 2
NOT_AVAILABLE = "not available on this server"


class Out:
    def __init__(self, as_json: bool) -> None:
        self.as_json = as_json

    def emit(self, obj, human) -> None:
        if self.as_json:
            print(json.dumps(obj, indent=2, default=str))
        else:
            text = human(obj) if callable(human) else human
            if text:
                print(text)


def _fmt_xyz(v) -> str:
    if not v:
        return "-"
    return " ".join(f"{a}{x:.3f}" if isinstance(x, (int, float)) else f"{a}-" for a, x in zip("XYZ", v))


def _refused(out: Out, r: Reply) -> int:
    msg = r.data.get("error") if isinstance(r.data, dict) else str(r.data)
    out.emit({"code": r.code, **(r.data if isinstance(r.data, dict) else {"data": r.data})},
             f"refused ({r.code}): {msg}")
    return ERR


# ---------------------------------------------------------------- formatters
def h_status(d: dict) -> str:
    m, j, a = d["machine"], d["job"], d["approvals"]
    lines = [f"machine  {m.get('state') or 'not connected'}"
             f"{'  homed' if m.get('homed') else '  NOT homed'}{'  busy: ' + m['busy'] if m.get('busy') else ''}",
             f"mpos     {_fmt_xyz(m.get('mpos'))}", f"wpos     {_fmt_xyz(m.get('wpos'))}"]
    if m.get("tripped"):
        lines.append(f"TRIPPED  {m['tripped']}")
    if m.get("motion"):
        mo = m["motion"]
        lines.append(f"motion   {mo.get('kind')} {mo.get('state') or ''} line {mo.get('line')}/{mo.get('of')}")
    lines.append(f"job      {j.get('id') or 'none loaded'}"
                 + (f"  dfm {'OK' if j.get('dfm_ok') else 'NOT OK'}  air {j.get('air_mm')} mm" if j.get("loaded") else ""))
    lines.append(f"approvals pending: {a['pending']}" + (f" ({', '.join(a['ids'])})" if a["ids"] else ""))
    return "\n".join(lines)


def h_card(c: dict) -> str:
    lines = [f"[{c['status']}] {c['id']}  {c['title']}  (by {c['requested_by']})"]
    lines += [f"    {s}" for s in c.get("summary") or []]
    if c["status"] == "pending":
        lines.append(f"    expires in {c['expires_in_s']:.0f} s"
                     + ("; needs the human's confirm" if c.get("needs_confirm") else ""))
    if c.get("error"):
        lines.append(f"    error: {c['error']}")
    return "\n".join(lines)


def h_plan(p: dict) -> str:
    head = f"{'OK' if p.get('ok') else 'REFUSED'} {p.get('kind')} '{p.get('name')}'"
    if p.get("ok"):
        head += f": {len(p.get('path') or [])} points, ~{p.get('est_s', 0):.0f} s, bbox {p.get('bbox')}"
    lines = [head] + [f"  why: {w}" for w in p.get("why") or []]
    lines += [f"  warning: {w.get('msg') if isinstance(w, dict) else w}" for w in p.get("clamp_warnings") or []]
    if p.get("ok"):
        lines.append("  (to run it: request-run with the same arguments; a person approves it in Studio)")
    return "\n".join(lines)


# ---------------------------------------------------------------- arg helpers
def _params_kv(items: list[str] | None) -> dict:
    out = {}
    for it in items or []:
        k, sep, v = it.partition("=")
        if not sep:
            raise SystemExit(f"--param {it!r}: use key=value")
        try:
            out[k] = json.loads(v)
        except ValueError:
            out[k] = v
    return out


def _target(a) -> dict:
    t = {k: getattr(a, k) for k in ("x", "y", "z") if getattr(a, k) is not None}
    if not t:
        raise SystemExit("give at least one of --x --y --z")
    body = {"target": t}
    if a.frame:
        body["frame"] = a.frame
    if a.feed is not None:
        body["feed"] = a.feed
    return body


def _add_target(p) -> None:
    for k in ("x", "y", "z"):
        p.add_argument(f"--{k}", type=float)
    p.add_argument("--frame", choices=("machine", "work"))
    p.add_argument("--feed", type=float)


# ---------------------------------------------------------------- commands
def c_status(c: Client, a, out: Out) -> int:
    r = c.get("/api/agent/status")
    if not r.ok:
        return _refused(out, r)
    out.emit(r.data, h_status)
    return OK


def c_watch(c: Client, a, out: Out) -> int:
    n = 0
    while a.count is None or n < a.count:
        r = c.get("/api/twin/state")
        if not r.ok:
            return _refused(out, r)
        d = r.data
        out.emit(d, lambda d: f"{time.strftime('%H:%M:%S')}  {d.get('state') or '-':6} mpos {_fmt_xyz(d.get('mpos'))}"
                              f"  wpos {_fmt_xyz(d.get('wpos'))}  {(d.get('motion') or {}).get('kind') or ''}")
        n += 1
        if a.count is None or n < a.count:
            time.sleep(a.interval)
    return OK


def _simple_get(path: str, human):
    def run(c: Client, a, out: Out) -> int:
        r = c.get(path)
        if not r.ok:
            return _refused(out, r)
        out.emit(r.data, human)
        return OK
    return run


def h_positions(d) -> str:
    return "\n".join(f"{p['name']:<28} {_fmt_xyz(p['mpos'])}  {p.get('note') or ''}" for p in d) or "no positions"


def h_jobs(d) -> str:
    return "\n".join(f"{j['id']:<44} dfm {'OK ' if j['dfm_ok'] else 'NOT'}" for j in d) or "no jobs"


def h_demos(d) -> str:
    return "\n".join(f"{x['id']:<20} {x['desc']}" for x in d)


def h_machines(d) -> str:
    return "\n".join(f"{m['id']}: {m['name']} ({m['kind']}, {m['controller']}) connected={m['connected']} "
                     f"homed={m['homed']}" for m in d)


def h_sessions(d) -> str:
    rows = [f"{s['id']:<30} serial {s['serial_bytes'] or 0:>10} B" for s in d["sessions"]]
    return "\n".join([f"base {d['base']} (current {d['current']})"] + rows)


def c_approvals(c: Client, a, out: Out) -> int:
    r = c.get("/api/approvals", status=a.status)
    if not r.ok:
        return _refused(out, r)
    out.emit(r.data, lambda d: "\n".join(h_card(x) for x in d["approvals"]) or "no approvals")
    return OK


def c_load(c: Client, a, out: Out) -> int:
    r = c.post("/api/job/load", {"id": a.job_id})
    if not r.ok:
        return _refused(out, r)
    out.emit(r.data["job"], lambda j: f"loaded {j['id']}: {j['segments']} segments, DFM {'OK' if j['dfm_ok'] else 'NOT OK'}")
    return OK


def h_check(chk) -> str:
    if not chk:
        return "no check yet: load a job and set work zero (XY and Z)"
    lines = []
    for mode, v in chk.items():
        if v.get("ok"):
            lines.append(f"{mode:<10} OK  ~{v['est_s']} s, {v['lines']} lines, lo {_fmt_xyz(v['lo'])} hi {_fmt_xyz(v['hi'])}")
        else:
            lines.append(f"{mode:<10} NO  {v.get('error')}")
    return "\n".join(lines)


def c_check(c: Client, a, out: Out) -> int:
    r = c.get("/api/agent/status")
    if not r.ok:
        return _refused(out, r)
    out.emit(r.data["job"].get("check"), h_check)
    return OK


def c_plan(c: Client, a, out: Out) -> int:
    if a.what == "move":
        r = c.post("/api/move/plan", _target(a))
    else:
        if not a.id:
            raise SystemExit("plan demo <id>")
        r = c.post("/api/demo/plan", {"id": a.id, "params": _params_kv(a.param)})
    if not r.ok:
        return _refused(out, r)
    out.emit(r.data, h_plan)
    return OK if r.data.get("ok") else ERR


def c_simulate(c: Client, a, out: Out) -> int:
    body = {"mode": a.mode, "speed": a.speed}
    if a.job_id:
        body["job_id"] = a.job_id
    if a.max_lines:
        body["max_lines"] = a.max_lines
    r = c.post("/api/simulate", body)
    if not r.ok:
        return _refused(out, r)
    rec = r.data
    if not a.no_wait:
        end = time.monotonic() + a.timeout
        while rec.get("state") == "running" and time.monotonic() < end:
            time.sleep(0.5)
            rec = c.get(f"/api/simulate/{rec['id']}").data

    def human(s):
        if s["state"] != "done":
            return f"simulation {s['id']} {s['state']}" + (f": {s['error']}" if s.get("error") else "")
        res = s["result"]
        return (f"simulated {res['job']} ({res['mode']}): {res['state']}, {res['sent']}/{res['N']} lines, "
                + (f"machine time {res['time']['model_s']} s on the simulator's model, runner estimate "
                   f"{res['time']['runner_est_s']} s (playback {res['time']['wall_s']} s)" if res.get("time") else
                   f"sim {res['sim_s']} s (runner estimate {res['est_s_runner']} s)")
                + f", starved lines {res['starved_lines']}"
                + (f", error {res['error']}" if res.get("error") else ""))
    out.emit(rec, human)
    return OK if rec.get("state") in ("done", "running") else ERR


def _request_params(a) -> tuple[str, dict]:
    w = a.what
    if w == "job":
        if a.mode not in ("air", "real"):
            raise SystemExit("request-run job --mode air|real")
        p = {"mode": a.mode}
        if a.comp is not None:
            p["comp"] = a.comp
        if a.gov:
            p["gov"] = True
        return "job.run", p
    if w == "move":
        return "move", _target(a)
    if w == "demo":
        if not a.id:
            raise SystemExit("request-run demo <id>")
        return "demo", {"id": a.id, "params": _params_kv(a.param)}
    if w == "jog":
        if not a.axis or a.dist is None:
            raise SystemExit("request-run jog --axis X --dist 1 [--feed 600]")
        p = {"axis": a.axis, "dist": a.dist}
        if a.feed is not None:
            p["feed"] = a.feed
        return "jog", p
    return {"home": "home", "unlock": "unlock", "continue": "job.continue", "resume": "motion.resume"}[w], {}


def c_request_run(c: Client, a, out: Out) -> int:
    action, params = _request_params(a)
    r = c.request_approval(action, params, a.reason)
    if not r.ok:
        return _refused(out, r)
    card = r.data
    if not out.as_json:
        print(h_card(card))
        print(f"waiting up to {a.timeout:.0f} s for a person to approve it in Studio ...", flush=True)
    if a.no_wait:
        out.emit(card, None)
        return OK
    r = c.wait_approval(card["id"], a.timeout)
    card = r.data if r.ok else card
    out.emit(card, h_card)
    return OK if card.get("status") == "executed" else DECLINED


def c_snapshot(c: Client, a, out: Out) -> int:
    code, data, ctype = c.get_bytes("/api/live.jpg")
    if code != 200 or not ctype.startswith("image/"):
        out.emit({"code": code}, f"no camera frame ({code})")
        return ERR
    with open(a.out, "wb") as fh:
        fh.write(data)
    out.emit({"path": a.out, "bytes": len(data)}, f"wrote {a.out} ({len(data)} bytes)")
    return OK


def c_namespace(ns: str):
    def run(c: Client, a, out: Out) -> int:
        path = f"/api/{ns}" + ("/" + a.path.strip("/") if a.path else "")
        if a.post is not None:
            try:
                body = json.loads(a.post)
            except ValueError as exc:
                raise SystemExit(f"--post: JSON ({exc})") from exc
            r = c.post(path, body)
        else:
            r = c.get(path)
        if r.missing and isinstance(r.data, dict) and r.data.get("error") == NOT_AVAILABLE:
            out.emit({"available": False, "namespace": ns}, f"{ns}: {NOT_AVAILABLE}")
            return ERR
        if not r.ok:
            return _refused(out, r)
        out.emit(r.data, lambda d: json.dumps(d, indent=2, default=str))
        return OK
    return run


# ---------------------------------------------------------------- features and the tool library
def _sets(pairs: list[str] | None) -> dict:
    """--set k=v (v parsed as JSON when it is JSON: numbers, lists, true/false; else a string)."""
    out: dict = {}
    for kv in pairs or []:
        k, sep, v = kv.partition("=")
        if not sep or not k:
            raise SystemExit(f"--set {kv!r}: key=value")
        try:
            out[k] = json.loads(v)
        except ValueError:
            out[k] = v
    return out


def _emit(out: Out, r: Reply) -> int:
    if not r.ok:
        return _refused(out, r)
    out.emit(r.data, lambda d: json.dumps(d, indent=2, default=str))
    return OK


def c_feature(c: Client, a, out: Out) -> int:
    body = {"op": a.op, **_sets(a.set)}
    if a.base_rev is not None:
        body["base_rev"] = a.base_rev
    return _emit(out, c.post(f"/api/jobs/{a.job}/features", body))


def c_tools(c: Client, a, out: Out) -> int:
    b = _sets(a.set)
    if a.action == "list":
        return _emit(out, c.get("/api/tools"))
    if a.action == "check":
        return _emit(out, c.post("/api/tools/check", b))
    if a.action == "add":
        return _emit(out, c.post("/api/tools", {"tool": b}))
    if not a.key:
        raise SystemExit(f"tools {a.action}: give the tool key")
    if a.action == "edit":
        return _emit(out, c.put(f"/api/tools/{a.key}", b))
    if a.action == "measure":
        return _emit(out, c.post(f"/api/tools/{a.key}/measure", b))
    return _emit(out, c.delete(f"/api/tools/{a.key}"))


# ---------------------------------------------------------------- parser
def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agentapi", description="Studio from the shell (motion needs a person's approval)")
    p.add_argument("--url", default=DEFAULT_URL)
    p.add_argument("--agent", default=None, help="name shown on approval cards (default $STUDIO_AGENT or 'agent')")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status").set_defaults(fn=c_status)
    w = sub.add_parser("watch")
    w.add_argument("--interval", type=float, default=1.0)
    w.add_argument("--count", type=int)
    w.set_defaults(fn=c_watch)
    for name, path, human in (("machines", "/api/machines", h_machines), ("positions", "/api/positions", h_positions),
                              ("jobs", "/api/jobs", h_jobs), ("demos", "/api/demos", h_demos),
                              ("sessions", "/api/sessions", h_sessions)):
        sub.add_parser(name).set_defaults(fn=_simple_get(path, human))
    ap = sub.add_parser("approvals")
    ap.add_argument("--status", choices=("pending", "executed", "denied", "expired", "stale", "failed"))
    ap.set_defaults(fn=c_approvals)
    lp = sub.add_parser("load")
    lp.add_argument("job_id")
    lp.set_defaults(fn=c_load)
    sub.add_parser("check").set_defaults(fn=c_check)
    pp = sub.add_parser("plan")
    pp.add_argument("what", choices=("move", "demo"))
    pp.add_argument("id", nargs="?")
    pp.add_argument("--param", action="append")
    _add_target(pp)
    pp.set_defaults(fn=c_plan)
    sp = sub.add_parser("simulate")
    sp.add_argument("job_id", nargs="?")
    sp.add_argument("--mode", default="air", choices=("air", "real"))
    sp.add_argument("--speed", type=float, default=10.0)
    sp.add_argument("--max-lines", type=int)
    sp.add_argument("--no-wait", action="store_true")
    sp.add_argument("--timeout", type=float, default=600.0)
    sp.set_defaults(fn=c_simulate)
    rp = sub.add_parser("request-run")
    rp.add_argument("what", choices=("job", "move", "demo", "jog", "home", "unlock", "continue", "resume"))
    rp.add_argument("id", nargs="?")
    rp.add_argument("--mode", choices=("air", "real"))
    rp.add_argument("--comp", dest="comp", action="store_true", default=None)
    rp.add_argument("--no-comp", dest="comp", action="store_false")
    rp.add_argument("--gov", action="store_true")
    rp.add_argument("--axis", choices=("X", "Y", "Z", "x", "y", "z"))
    rp.add_argument("--dist", type=float)
    rp.add_argument("--param", action="append")
    rp.add_argument("--reason")
    rp.add_argument("--timeout", type=float, default=120.0)
    rp.add_argument("--no-wait", action="store_true")
    _add_target(rp)
    rp.set_defaults(fn=c_request_run)
    sn = sub.add_parser("snapshot")
    sn.add_argument("--out", default="snapshot.jpg")
    sn.set_defaults(fn=c_snapshot)
    fp = sub.add_parser("feature", help="edit a job's features: add | update | mark | remove | job")
    fp.add_argument("job")
    fp.add_argument("op", choices=("add", "update", "mark", "remove", "job"))
    fp.add_argument("--set", action="append", metavar="KEY=VALUE",
                    help="e.g. kind=hole x=10 y=12 dia=5 depth=2; id=<feature> matters=fit tolerance_mm=0.02")
    fp.add_argument("--base-rev", type=int)
    fp.set_defaults(fn=c_feature)
    tp = sub.add_parser("tools", help="the shop's tool library")
    tp.add_argument("action", nargs="?", default="list", choices=("list", "add", "edit", "measure", "remove", "check"))
    tp.add_argument("key", nargs="?")
    tp.add_argument("--set", action="append", metavar="KEY=VALUE",
                    help="e.g. kind=flat dia_mm=6.35 flutes=3 stickout_mm=19; check: tools=[\"102\"] material=6061")
    tp.set_defaults(fn=c_tools)
    from . import cli_studio
    cli_studio.add(sub, _refused)
    for ns, help_ in (("learn", cli_studio.LEARN_HELP), ("intent", cli_studio.INTENT_HELP)):
        np_ = sub.add_parser(ns, help=help_, description=help_)
        np_.add_argument("path", nargs="?", default="", help=help_)
        np_.add_argument("--post", help="JSON body: POST instead of GET")
        np_.set_defaults(fn=c_namespace(ns))
    return p


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    out = Out(a.json)
    try:
        c = Client(a.url, a.agent or None)
        print(target_note(c.url), file=sys.stderr)  # stderr: --json output stays clean
        return a.fn(c, a, out)
    except StudioError as exc:
        out.emit({"error": str(exc)}, f"error: {exc}")
        return ERR


if __name__ == "__main__":
    sys.exit(main())
