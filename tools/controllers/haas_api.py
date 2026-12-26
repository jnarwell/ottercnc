"""/api/haas/* : Haas machines in Studio (agentapi.routes delegates the namespace here).

  POST probe {host, mtc_port?, mdc_port?}       which services answer; if none, the setting to change
  POST add {host, mtc_port?, mdc_port?, name?}  person only: create the machine (kind mill, VF template),
                                                learn on connect, remember it in Studio's machines
  GET  <id>/status                              connection, last snapshot, passive-learning fit
  GET  <id>/control                             the read from the control (control.json) + raw captures
  POST <id>/relearn                             person only: read the control again
  POST <id>/preview {job_id, ...}               the Haas program for a job, not saved
  POST <id>/save {job_id, folder, number, units, work_offset, tool_map, rpm, coolant, overwrite}
                                                person only: write O#####.nc to a USB stick / Net Share
  POST <id>/stream {job_id, ...}                DNC: refused unless dnc_enabled (off by default)
  POST <id>/dnc {enabled}                       person only: the machine's DNC setting
  POST <id>/folder {folder}                     person only: where programs are saved (Net Share or USB);
                                                it must be a folder this computer can write to
  POST <id>/options {optional_stop}             person only: M01 before each tool change (on by default)

Studio only reads a Haas (controllers.haas has no write path). Programs go to the machine as files
the machinist loads and proves out himself. Per-machine state: machines/<id>/haas.json (address,
ports, dnc_enabled, last folder, next program number).
"""
from __future__ import annotations

import re

import datetime as dt
import json
import threading
import time
from pathlib import Path

from controllers import haas as H
from controllers import haas_capture as HC
from controllers import haas_proto as HP
from learn import haas_learn as HL
from learn import haas_passive as HPV
from learn import profile as P

PERSON_ONLY = {"add", "relearn", "save", "dnc", "stream", "link", "folder", "probe", "options"}  # probe: no network scans by an agent
POLL_S = 0.5  # the twin animates from this; MDC reads stay well under the control's pace
SAVE_EVERY_S = 30.0
# optional_stop: M01 before each tool change after the first (cam/posts/haas.py), on until the person turns it off
DEFAULT_LINK = {"dnc_enabled": False, "save_folder": "", "next_program": 1001, "optional_stop": True}
PROGRAMS_DIR = "Haas programs"   # in the data folder: where programs go until the person picks a folder


def default_folder(mid: str) -> Path:
    """<data folder>/Haas programs/<machine>: a folder that exists, so the first program can be saved
    without typing a path; the person changes it to the USB stick or the Net Share."""
    import dataroot
    d = dataroot.data_root() / PROGRAMS_DIR / mid
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_folder(mid: str, ln: dict) -> str:
    return ln.get("save_folder") or str(default_folder(mid))


def _root(app) -> Path | None:
    return getattr(app, "machines_root", None)


def link_path(mid: str, root) -> Path:
    return P.machine_dir(mid, root) / "haas.json"


def load_link(mid: str, root) -> dict:
    try:
        return {**DEFAULT_LINK, **json.loads(link_path(mid, root).read_text())}
    except (OSError, ValueError):
        pass
    # a Haas with no link: added from the library, never connected. Its programs are saved to a folder
    # like any Haas's; nothing reads its control (host "")
    try:
        prof = P.load_profile(mid, root)
    except P.ProfileError:
        prof = None
    if prof and str(prof.get("controller") or "").lower().startswith("haas"):
        return {**DEFAULT_LINK, "host": "", "mtc_port": HP.MTC_DEFAULT_PORT, "mdc_port": HP.MDC_DEFAULT_PORT, "serial": ""}
    raise H.HaasError(f"{mid} is not a Haas machine in OtterCNC")


def _connected(mid: str, ln: dict) -> None:
    """Reading the control needs its address: a Haas added from the library has none yet."""
    if not ln.get("host"):
        raise H.HaasError(f"{mid} is not connected: OtterCNC has no address for its control. Connect it on the "
                          "machine page (Add a machine, Haas) to read its tools, offsets and limits")


def save_link(mid: str, link: dict, root) -> dict:
    P.write_json(link_path(mid, root), link)
    return link


def _ports(b: dict) -> tuple[str, int, int]:
    host = str(b.get("host") or "").strip()
    mt = int(b.get("mtc_port") or HP.MTC_DEFAULT_PORT)
    md = int(b.get("mdc_port") or HP.MDC_DEFAULT_PORT)
    for p in (mt, md):
        if not 0 < p < 65536:
            raise ValueError("ports are 1-65535")
    return host, mt, md


# ---------------------------------------------------------------- watching (passive learning)
class Watch:
    """One reader per machine, polled while Studio runs: the last snapshot for the UI, and every
    snapshot fed to passive learning. Reads only."""

    def __init__(self, app, mid: str) -> None:
        self.app, self.mid, self.root = app, mid, _root(app)
        ln = load_link(mid, self.root)
        self.reader = H.HaasReader(ln["host"], ln["mtc_port"], ln["mdc_port"])
        self.reader.known = True  # it answered when it was added: silence now means off, not a setting
        self.last: dict | None = None
        self.error = ""
        self.learner: HPV.PassiveLearner | None = None
        self.running_captured = HC.taken(mid, "running", self.root)
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True, name=f"haas-{mid}")
        self._t.start()

    def _learner(self) -> HPV.PassiveLearner | None:
        if self.learner is None:
            ctl = HL.load_control(self.mid, self.root)
            prof = P.load_profile(self.mid, self.root)
            pw = prof["params"]["spindle_power_w"]["value"]
            if ctl and pw:
                self.learner = HPV.PassiveLearner(self.mid, self.root, rated_power_w=pw, control=ctl)
        return self.learner

    def reload_programs(self) -> None:
        if self.learner is not None:
            self.learner.programs = HPV.load_programs(self.mid, self.root)

    def _run(self) -> None:
        saved = time.monotonic()
        while not self._stop.is_set():
            try:
                snap = self.reader.snapshot()
                self.last, self.error = snap, ""
                if snap["state"] == "Run" and not self.running_captured:
                    self._capture_running()
                lp = self._learner()
                if lp is not None:
                    lp.feed(snap)
                    if time.monotonic() - saved > SAVE_EVERY_S:
                        lp.save()
                        saved = time.monotonic()
            except (H.HaasError, OSError, ValueError) as exc:
                self.error = str(exc)
                self.reader.found = None  # probe again next time
            self._stop.wait(POLL_S)

    def _capture_running(self) -> None:
        """Once per machine, the replies while a program runs (they differ from idle ones)."""
        self.running_captured = True
        try:
            HC.save_once(self.mid, "running", lambda: H.capture_with(self.reader), self.root)
        except (H.HaasError, OSError, ValueError) as exc:
            self.error = f"raw capture: {exc}"

    def close(self) -> None:
        self._stop.set()
        self.reader.close()


def watches(app) -> dict[str, Watch]:
    w = getattr(app, "_haas_watches", None)
    if w is None:
        w = {}
        app._haas_watches = w
    return w


def watch(app, mid: str) -> Watch:
    ws = watches(app)
    if mid not in ws:
        _connected(mid, load_link(mid, _root(app)))
        ws[mid] = Watch(app, mid)
    return ws[mid]


# ---------------------------------------------------------------- actions
def probe(b: dict) -> dict:
    host, mt, md = _ports(b)
    r = H.HaasReader(host, mt, md, timeout=float(b.get("timeout") or 2.0))
    try:
        f = r.probe()
        out = f.public(host)
        if f.ok:
            ident = r.identity()
            out["identity"] = ident
        return out
    finally:
        r.close()


def add(app, b: dict) -> dict:
    root = _root(app)
    host, mt, md = _ports(b)
    r = H.HaasReader(host, mt, md)
    try:
        f = r.probe()
        if not f.ok:
            raise H.HaasError(f.message(host))
        ident = r.identity()
        serial = str(ident.get("serial") or "")
        mid = _same_haas(root, host, mt, md, serial)
        updated = bool(mid)
        if mid:  # the same control again: keep its machine, refresh the link, learn again
            label = P.load_profile(mid, root)["name"]
            save_link(mid, {**load_link(mid, root), "host": host, "mtc_port": mt, "mdc_port": md, "serial": serial}, root)
        else:
            model = ident.get("model") or "Haas"
            label = str(b.get("name") or f"Haas {HL.model_key(model) or model}")[:80]
            base = "-".join("".join(c if c.isalnum() else " " for c in label.lower()).split())[:50] or "haas"
            mid, i = base, 2
            while (P.machine_dir(mid, root) / "profile.json").exists():
                mid, i = f"{base}-{i}", i + 1
            HL.create_haas_machine(mid, label, model, ident.get("software", ""), root,
                                   generation=ident.get("generation", ""))
            save_link(mid, {**DEFAULT_LINK, "host": host, "mtc_port": mt, "mdc_port": md, "serial": serial,
                            "added": dt.datetime.now().isoformat(timespec="seconds")}, root)
        got = HL.learn_on_connect(mid, r, root)
    finally:
        r.close()
    _drop_watch(app, mid)  # the next read uses the link as saved now, not the reader it had
    sim = getattr(app, "haas_sim", None)
    if sim is not None and host in ("127.0.0.1", "localhost") and mt == sim.mtc_port:
        from controllers.haas_sim import demo_program  # the simulator's program was written by our post
        HPV.save_cut_map(mid, 1234, demo_program()[1], "G54", root, name="simulator side cuts")
    return {"machine": mid, "name": label, "identity": ident, "profile_keys": got["profile_keys"],
            "tools": len(got["read"]["tool_table"]), "units": got["read"]["units"], "found": f.public(host),
            "updated": updated}


def _drop_watch(app, mid: str) -> None:
    w = watches(app).pop(mid, None)
    if w is not None:
        w.close()


def relink(app, mid: str, b: dict) -> dict:
    """A new address or ports for a Haas already added (haas N4): it must answer there, and be the
    same control (serial) when both say one. Reads nothing into the profile."""
    root = _root(app)
    ln = load_link(mid, root)
    host, mt, md = _ports(b)
    r = H.HaasReader(host, mt, md)
    try:
        f = r.probe()
        if not f.ok:
            raise H.HaasError(f.message(host))
        serial = str(r.identity().get("serial") or "")
    finally:
        r.close()
    if serial and ln.get("serial") and serial != ln["serial"]:
        raise H.HaasError(f"the Haas at {host} is another machine (serial {serial}, this one is {ln['serial']}): "
                          "add it as a new machine instead")
    save_link(mid, {**ln, "host": host, "mtc_port": mt, "mdc_port": md, "serial": serial or ln.get("serial", "")}, root)
    _drop_watch(app, mid)
    return {"machine": mid, "host": host, "ports": {"mtconnect": mt, "mdc": md}, "found": f.public(host)}


def _same_haas(root, host: str, mt: int, md: int, serial: str) -> str | None:
    """The machine already linked to this control: same serial, or same address and ports."""
    for m in P.list_machines(root):
        try:
            ln = load_link(m["id"], root)
        except H.HaasError:
            continue
        if (serial and ln.get("serial") == serial) or (ln["host"], ln["mtc_port"], ln["mdc_port"]) == (host, mt, md):
            return m["id"]
    return None


def status(app, mid: str) -> dict:
    ln = load_link(mid, _root(app))
    if not ln["host"]:   # not connected: no reader polls an address it does not have
        return {"machine": mid, "host": "", "ports": {"mtconnect": ln["mtc_port"], "mdc": ln["mdc_port"]},
                "snapshot": None, "error": "", "connected": False, "dnc_enabled": bool(ln["dnc_enabled"]),
                "save_folder": save_folder(mid, ln), "default_folder": str(default_folder(mid)),
                "optional_stop": bool(ln["optional_stop"]), "next_program": ln["next_program"], "passive": {},
                "spindle_max_rpm": _max_rpm(mid, _root(app)), "learned_at": _read_at(mid, _root(app)), "read_only": True}
    w = watch(app, mid)
    fit = w.learner.fit() if w.learner is not None else {}
    return {"machine": mid, "host": ln["host"], "ports": {"mtconnect": ln["mtc_port"], "mdc": ln["mdc_port"]},
            "snapshot": w.last, "error": w.error, "dnc_enabled": bool(ln["dnc_enabled"]),
            "save_folder": save_folder(mid, ln), "default_folder": str(default_folder(mid)),
            "optional_stop": bool(ln["optional_stop"]), "next_program": ln["next_program"], "passive": fit, "connected": True,
            "spindle_max_rpm": _max_rpm(mid, w.root), "learned_at": _read_at(mid, w.root), "read_only": True}


def _read_at(mid: str, root) -> str | None:
    """When the control was last read (offsets, tool table): the page re-reads them when it changes."""
    try:
        return str(HL.control_path(mid, root).stat().st_mtime_ns)
    except OSError:
        return None


def _max_rpm(mid: str, root) -> float | None:
    try:
        return P.load_profile(mid, root)["params"]["spindle_max_rpm"]["value"]
    except (P.ProfileError, KeyError):
        return None


def _job_dirs(app, job_id: str) -> list[Path]:
    from jobrun import job_dir
    root = Path(app.jobs.root)
    d = job_dir(root, str(job_id)).parent
    dirs = sorted(p.parent for p in d.glob("*/job.nc"))
    if not dirs:
        raise H.HaasError("this job has no programs yet: write it in Setup first")
    # the plan's cutting order (intent.api writes programs.json), not the folder names' order
    try:
        order = json.loads((d / "programs.json").read_text()).get("order") or []
    except (OSError, ValueError, AttributeError):
        order = []
    rank = {n: i for i, n in enumerate(order)}
    return sorted(dirs, key=lambda p: (rank.get(p.name, len(rank)), p.name))


def _units(b: dict, ctl: dict, app=None) -> str:
    """the program's units: what Cut asked for, else the control's Setting 9 once read, else the units the
    person chose for OtterCNC (a Haas not read yet should not default an inch shop to mm)"""
    if b.get("units"):
        return b["units"]
    if ctl.get("units") in ("inch", "mm"):
        return ctl["units"]
    if app is None:
        return "mm"
    from studioapi import settings as S
    return "inch" if S.load(app).get("units") == "in" else "mm"


TOOL_DIA_SLACK_MM = 0.1  # a T number the person gave may differ this much from the planned size (wear, a measured tool)


def _size(mm: float) -> str:
    inch = mm / 25.4
    for den in (2, 4, 8, 16, 32, 64):
        if abs(inch * den - round(inch * den)) < 1e-3:
            n = round(inch * den)
            return f"{n}/{den} in" if n % den else f"{n // den} in"
    return f"{mm:.3f}".rstrip("0").rstrip(".") + " mm"


def check_tools(blocks, table: dict | None) -> None:
    """Every T the program uses must be the control's own tool: in its tool table, with a length
    offset (G43 H<n> with no offset drives the spindle nose to the work offset), and the size the
    path was planned for. Refuses with the change to make (cam.posts.PostError)."""
    from cam.posts import PostError
    if table is None:
        raise PostError("OtterCNC has not read this control's tool table, so it cannot check the T numbers: "
                        "read the control again on the machine page")
    for t in blocks:
        row = table.get(str(t.number)) or table.get(t.number)
        size, name = _size(t.diameter_mm), str(t.name or t.plan_tool)
        what = f"the {name} tool" if size.replace(" ", "").lower() in name.replace(" ", "").lower() else f"the {size} tool ({name})"
        if not row:
            raise PostError(f"T{t.number} is not in the control's tool table, so it has no length offset there. "
                            f"Set it up at the control and read the control again, or give {what} another T number")
        if not row.get("length_mm"):
            raise PostError(f"T{t.number} has no length offset on the control (G43 H{t.number:02d} would use zero). "
                            "Touch it off at the control and read the control again, or pick another T number")
        dia = row.get("diameter_mm")
        if dia and abs(float(dia) - t.diameter_mm) > TOOL_DIA_SLACK_MM:
            raise PostError(f"T{t.number} on the control is {_size(float(dia))}, but this path is for {what}. "
                            "Give the T number of that tool")


def build(app, mid: str, b: dict):
    from cam import posts
    from cam.posts import fromjob as FJ
    root = _root(app)
    ctl = HL.load_control(mid, root) or {}
    prof = P.load_profile(mid, root)
    max_rpm = prof["params"]["spindle_max_rpm"]["value"]
    dirs = _job_dirs(app, b["job_id"])
    meta = FJ.plan_meta(dirs)
    prog = FJ.build_program(dirs, name=str(b.get("name") or meta["name"] or dirs[0].parent.name),
                            number=int(b.get("number") or load_link(mid, root)["next_program"]), units=_units(b, ctl, app),
                            work_offset=str(b.get("work_offset") or "G54"), tool_map=b.get("tool_map") or {},
                            rpm=b.get("rpm") or {}, coolant=str(b.get("coolant") or "flood"),
                            control_tools=ctl.get("tool_table") or {}, max_rpm=max_rpm,
                            stamp=dt.date.today().isoformat(), optional_stop=_optional_stop(b, load_link(mid, root)))
    if not ctl and not load_link(mid, root)["host"]:
        from cam.posts import PostError
        raise PostError("This Haas is not connected, so OtterCNC has no tool table to check the T numbers and "
                        "length offsets against. Connect it on the machine page (Add a machine, Haas) and the "
                        "program can be saved")
    check_tools(prog.tools, ctl.get("tool_table") if ctl else None)
    post = posts.get("haas")
    text = post.write(prog)
    cuts = FJ.cut_map(dirs, {t.plan_tool: t.number for t in prog.tools})
    return prog, post, text, cuts


def _optional_stop(b: dict, ln: dict) -> bool:
    """M01 between tools: the request's choice, else the machine's (on by default)."""
    v = b.get("optional_stop")
    return bool(ln.get("optional_stop", True)) if v is None else bool(v)


def other_machine(mid: str, machines: list[str]) -> str | None:
    """The machine a plan was made for when it is not this one (the Cut page warns)."""
    others = [m for m in machines if m != mid]
    return others[0] if others else None


def _own_number(plan_tool: str) -> int | None:
    """A plan made from this Haas's tool table names its tools T<n>: that is the number (the row
    shows it even while something else, a speed, still has to be chosen)."""
    m = re.fullmatch(r"T(\d+)", str(plan_tool or ""))
    return int(m.group(1)) if m else None


def preview(app, mid: str, b: dict) -> dict:
    """The program, not saved. When it cannot be written as it stands (a speed or a tool number to
    choose), the answer still carries the plan's tools and the units, with the reason, so the Cut
    page can show the rows to fill in."""
    from cam.posts import PostError
    from cam.posts import fromjob as FJ
    root = _root(app)
    dirs = _job_dirs(app, b["job_id"])
    meta = FJ.plan_meta(dirs)
    head = {"units": _units(b, HL.load_control(mid, root) or {}, app), "plan_name": meta["name"],
            "made_for": other_machine(mid, meta["machines"])}
    try:
        prog, post, text, _ = build(app, mid, b)
    except PostError as exc:
        return {**head, "ok": False, "error": str(exc), "text": None, "filename": None,
                "need_rpm": getattr(exc, "tool_key", None),
                "tools": [{**t, "number": (b.get("tool_map") or {}).get(t["plan_tool"]) or _own_number(t["plan_tool"])}
                          for t in FJ.plan_tools(dirs)]}
    return {**head, "ok": True, "filename": post.filename(prog), "text": text, "lines": text.count("\n"), "units": prog.units,
            "tools": [{"number": t.number, "plan_tool": t.plan_tool, "name": t.name, "rpm": t.rpm,
                       "diameter_mm": t.diameter_mm} for t in prog.tools]}


def save(app, mid: str, b: dict) -> dict:
    from cam.posts import handoff
    root = _root(app)
    prog, post, text, cuts = build(app, mid, b)
    folder = str(b.get("folder") or "").strip()
    out = handoff.save(text, folder, post.filename(prog), overwrite=bool(b.get("overwrite")))
    HPV.save_cut_map(mid, prog.number, cuts, prog.work_offset, root, name=prog.name)
    ln = load_link(mid, root)
    save_link(mid, {**ln, "save_folder": folder, "next_program": max(ln["next_program"], prog.number + 1),
                    "optional_stop": _optional_stop(b, ln)}, root)
    w = watches(app).get(mid)
    if w is not None:
        w.reload_programs()
    return {"path": str(out), "filename": out.name, "lines": text.count("\n"), "units": prog.units,
            "tools": [t.number for t in prog.tools], "cut_moves": len(cuts)}


def stream(app, mid: str, b: dict) -> dict:
    from cam.posts import handoff
    ln = load_link(mid, _root(app))
    sender = handoff.DncSender(None, enabled=bool(ln["dnc_enabled"]))  # no DNC transport is wired in this build
    _, _, text, _ = build(app, mid, b)
    sender.send(text)
    return {"sent_lines": sender.sent_lines}


def relearn(app, mid: str) -> dict:
    root = _root(app)
    ln = load_link(mid, root)
    _connected(mid, ln)
    r = H.HaasReader(ln["host"], ln["mtc_port"], ln["mdc_port"])
    try:
        got = HL.learn_on_connect(mid, r, root)
    finally:
        r.close()
    w = watches(app).pop(mid, None)
    if w is not None:
        w.close()  # the next status starts a fresh watch with the new read
    return {"profile_keys": got["profile_keys"], "read_at": got["read"]["read_at"]}


def learn_run(app, tasks, mid: str, mode: str, root, agent, session: dict, test) -> object:
    """The "run" of a Haas learn test: a read, never motion. haas-control reads the control again;
    haas-passive-load hands over the spindle-load fit the watch gathered while the machinist's own
    programs (saved from OtterCNC) cut. Not enough cutting yet: the session stays in real_run with
    the reason, so the person runs more programs and reads again."""
    from learn import programme as PG
    from learn.run import RunRefused
    if mode != "real":
        raise RunRefused("A Haas test only reads the control: there is nothing to simulate. Use Read now.", 409)
    if agent:
        raise RunRefused("only a person may start the reading", 403)
    if session["phase"] != "real_run" or not session.get("approval"):
        raise RunRefused(f"the reading needs the session's approval first (phase is {session['phase']})", 409)
    load_link(mid, root)

    def work(report) -> dict:
        if test.analysis == "haas_control":
            # a read only: what it finds reaches the profile when the person accepts it at Review, not
            # before (hunt2 haas N5: relearn() wrote travel and rpm at the read, then Reject said nothing was)
            report(0.1, "reading the control", 5.0)
            ln = load_link(mid, root)
            _connected(mid, ln)
            r = H.HaasReader(ln["host"], ln["mtc_port"], ln["mdc_port"])
            try:
                read = HL.read_control(r)
            finally:
                r.close()
            result = {"read": read}
            src = f"haas:{mid}:control:{read['read_at']}"
        else:
            report(0.1, "reading the spindle load gathered so far", 1.0)
            w = watch(app, mid)
            result = {"fit": w.learner.fit() if w.learner is not None else {}}
            src = f"haas:{mid}:spindle-load:{_stamp()}"
        PG.record_run(mid, "real", {"ok": True, "run_dir": None, "error": None, "tests": []}, root)
        sess = PG.submit(mid, result, root, source=src)
        if sess["phase"] != "review":
            raise RuntimeError(sess.get("error") or "nothing to learn yet")
        return {"ok": True, "mode": "real", "session": sess}
    return tasks.start("learn-run", work, {"machine": mid, "test": test.id, "mode": "real", "session": session["id"],
                                           "planned_s": 5.0})


def _stamp() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def set_dnc(app, mid: str, b: dict) -> dict:
    if not isinstance(b.get("enabled"), bool):
        raise ValueError("enabled: true or false")
    root = _root(app)
    ln = save_link(mid, {**load_link(mid, root), "dnc_enabled": b["enabled"]}, root)
    P.append_history(mid, {"key": None, "before": None, "after": None, "actor": "user",
                           "evidence": {"event": "DNC setting", "dnc_enabled": ln["dnc_enabled"]}}, root)
    return {"dnc_enabled": ln["dnc_enabled"]}


def set_options(app, mid: str, b: dict) -> dict:
    """The machine's program options: optional_stop (M01 before each tool change after the first)."""
    if not isinstance(b.get("optional_stop"), bool):
        raise ValueError("optional_stop: true or false")
    root = _root(app)
    ln = save_link(mid, {**load_link(mid, root), "optional_stop": b["optional_stop"]}, root)
    return {"optional_stop": ln["optional_stop"]}


def set_folder(app, mid: str, b: dict) -> dict:
    """The folder programs are saved to (the guide's Net Share / USB step). Checked, then kept."""
    from controllers import machine_guide as G
    folder = str(b.get("folder") or "").strip()
    st, words = G.folder_state(folder)
    if st != G.ON:
        raise H.HaasError(words)
    root = _root(app)
    save_link(mid, {**load_link(mid, root), "save_folder": folder}, root)
    return {"save_folder": folder, "message": words}


def remember(app, mid: str, name: str, host: str) -> None:
    """Studio's machines list gains the Haas, and it becomes the active machine: the person just
    added it, so the app shows it, not the machine it opened on."""
    from studioapi import settings as S
    cur = S.load(app)
    ms = [m for m in cur["machines"] if m["id"] != mid]
    S.update(app, {"machines": ms + [{"id": mid, "name": name, "connection": {"kind": "haas", "host": host}}],
                   "active_machine": mid})


def probe_from_intake(app, mid: str) -> dict | None:
    """The probe and tool setter the person ticked in setup, recorded on the new Haas (a recorded
    fact; Studio sends no probe moves to a Haas). Nothing ticked: the entry is left alone."""
    from studioapi import probe as PB
    from studioapi import tester as T
    try:
        a = T.load_intake(app)
    except (OSError, ValueError):
        return None
    have = set(a.get("instruments") or [])
    pr = set(a.get("probing") or [])
    probe = "spindle_probe" in have or "probe" in pr or "both" in pr
    setter = "tool_sensor" in have or "tool_setter" in pr or "both" in pr
    kind = "probe-and-setter" if probe and setter else "spindle-probe" if probe else "tool-setter" if setter else None
    if kind is None or PB.get(mid, _root(app))["kind"] != "none":
        return None
    return PB.put(mid, {"kind": kind, "notes": "from your setup answers"}, _root(app))


def _relinked(app, mid: str, b: dict) -> dict:
    """relink, and Studio's machines list shows the new address (the active machine stays as it is)."""
    from studioapi import settings as S
    out = relink(app, mid, b)
    cur = S.load(app)
    ms = [({**m, "connection": {**(m.get("connection") or {}), "kind": "haas", "host": out["host"]}} if m["id"] == mid else m)
          for m in cur["machines"]]
    S.update(app, {"machines": ms})
    return out


# ---------------------------------------------------------------- HTTP
def handle(app, method: str, path: str, query: dict, body, agent: str | None):
    from cam.posts import PostError
    from cam.posts.handoff import DncDisabled, HandoffError
    b = body if isinstance(body, dict) else {}
    parts = [p for p in path.split("/") if p][2:]
    try:
        if method == "GET" and len(parts) == 2:
            mid, what = parts
            load_link(mid, _root(app))
            if what == "status":
                return 200, status(app, mid)
            if what == "control":
                c = HL.load_control(mid, _root(app)) or {}
                return 200, {**c, "captures": HC.summary(mid, _root(app))} if c else {}
            return None
        if method != "POST":
            return None
        if parts == ["probe"]:
            return 200, probe(b)
        if parts == ["add"]:
            if agent:
                return 403, {"error": "a person adds a machine in Studio"}
            out = add(app, b)
            remember(app, out["machine"], out["name"], str(b.get("host")))
            out["probe"] = probe_from_intake(app, out["machine"])
            return 200, out
        if len(parts) == 2:
            mid, what = parts
            if agent and what in PERSON_ONLY:
                return 403, {"error": "a person does this in Studio"}
            load_link(mid, _root(app))  # a Haas machine of this Studio, or a plain refusal
            fn = {"relearn": lambda: relearn(app, mid), "preview": lambda: preview(app, mid, b), "save": lambda: save(app, mid, b),
                  "stream": lambda: stream(app, mid, b), "dnc": lambda: set_dnc(app, mid, b),
                  "link": lambda: _relinked(app, mid, b), "folder": lambda: set_folder(app, mid, b),
                  "options": lambda: set_options(app, mid, b)}.get(what)
            if fn is None:
                return 404, {"error": f"no haas action {what!r}"}
            return 200, fn()
        return None
    except DncDisabled as exc:
        return 409, {"error": str(exc), "code": "dnc_off"}
    except (H.HaasError, PostError, HandoffError, P.ProfileError) as exc:
        return 409, {"error": str(exc)}
    except (KeyError, ValueError, TypeError) as exc:
        return 400, {"error": f"missing {exc}" if isinstance(exc, KeyError) else str(exc)}
