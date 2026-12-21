"""The CLI's Studio commands (audit 2 C12): what the page can do that an agent may also do.

  guide <job> [--post TEXT] [--since N]       read the job's guide, or post to it
  draft <job> <draft.json>                    an agent-drafted part into the job document
  step <file.step>                            STEP -> a 2.5D draft (needs STEP support on the server)
  gcode <file> [--preview] [--name NAME]      import a G-code file: --preview lists every line the
                                              transform rewrites; a file with rewrites needs a
                                              person's approval in Studio, and an import here is
                                              unreviewed (air cut only) until a person reviews it
  part-check <machine> <measurements.json>    measured part features -> the machine's history
  machine page|export <machine>               capabilities + next tests, or the profile file
  mdi <line> [--modal JSON]                   plan one G-code line (never sent as typed; running
                                              it is request-run move with a person's approval)

Adding, importing or removing machines and approving G-code are a person's, in Studio.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

LEARN_HELP = ("the Learn programme, as the server's /api/learn/<path>. e.g. "
              "'learn machines'; 'learn shapeoko4xl/state'; 'learn catalog'; "
              "'learn shapeoko4xl/session/start --post {\"test_id\": \"travel-check\"}'; "
              "'learn shapeoko4xl/session' (the session in progress)")
INTENT_HELP = ("the planner, as the server's /api/intent/<path>. e.g. "
               "'intent profile'; 'intent solve --post {\"job_spec\": {...}}'; 'intent tasks'; "
               "'intent plans/<plan_id>' (a solved plan, kept across restarts)")


def _read(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError as exc:
        raise SystemExit(f"{path}: {exc}") from exc


def _json_file(path: str):
    try:
        return json.loads(_read(path))
    except ValueError as exc:
        raise SystemExit(f"{path}: not JSON ({exc})") from exc


def _reply(out, r, refused) -> int:
    if not r.ok:
        return refused(out, r)
    out.emit(r.data, lambda d: json.dumps(d, indent=2, default=str))
    return 0


def add(sub, refused) -> None:
    """Register the commands on the CLI's subparsers; refused(out, reply) reports a refusal."""
    def cmd(name, fn, help_):
        p = sub.add_parser(name, help=help_)
        p.set_defaults(fn=lambda c, a, out: fn(c, a, out))
        return p

    def guide(c, a, out):
        if a.post is not None:
            return _reply(out, c.post(f"/api/guide/{a.job}/post", {"text": a.post}), refused)
        return _reply(out, c.get(f"/api/guide/{a.job}", since=a.since), refused)
    g = cmd("guide", guide, "read or post to a job's guide")
    g.add_argument("job")
    g.add_argument("--post", help="text to post")
    g.add_argument("--since", type=int, default=0)

    def draft(c, a, out):
        return _reply(out, c.post(f"/api/jobs/{a.job}/draft", {"draft": _json_file(a.file)}), refused)
    d = cmd("draft", draft, "draft a part into a job document")
    d.add_argument("job")
    d.add_argument("file", help="draft JSON (studioapi/draft.py's format)")

    def step(c, a, out):
        data = base64.b64encode(Path(a.file).read_bytes()).decode()
        return _reply(out, c.post("/api/studio/import/step", {"name": Path(a.file).name, "data_b64": data}),
                      refused)
    cmd("step", step, "STEP file -> 2.5D draft").add_argument("file")

    def gcode(c, a, out):
        body = {"name": a.name or Path(a.file).name, "text": _read(a.file)}
        path = "/api/studio/gcode/preview" if a.preview else "/api/studio/gcode"
        return _reply(out, c.post(path, body), refused)
    gc = cmd("gcode", gcode, "import (or --preview) a G-code file")
    gc.add_argument("file")
    gc.add_argument("--preview", action="store_true")
    gc.add_argument("--name")

    def part_check(c, a, out):
        return _reply(out, c.post(f"/api/studio/machines/{a.machine}/check", _json_file(a.file)), refused)
    pc = cmd("part-check", part_check, "record measured part features for a machine")
    pc.add_argument("machine")
    pc.add_argument("file", help='{"job", "title", "features": [{feature, nominal_mm, measured_mm, ...}]}')

    def machine(c, a, out):
        return _reply(out, c.get(f"/api/studio/machines/{a.machine}/{a.what}"), refused)
    m = cmd("machine", machine, "a machine's page (capabilities, next tests, history) or its profile file")
    m.add_argument("what", choices=("page", "export"))
    m.add_argument("machine")

    def mdi(c, a, out):
        modal = json.loads(a.modal) if a.modal else None
        return _reply(out, c.post("/api/mdi/plan", {"line": a.line, "modal": modal}), refused)
    md = cmd("mdi", mdi, "plan one G-code line (preview; running it needs a person's approval)")
    md.add_argument("line")
    md.add_argument("--modal", help='{"motion": "G0|G1", "distance": "G90|G91", "feed": n}')
