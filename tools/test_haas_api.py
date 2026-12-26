"""/api/haas/*: add a Haas by IP (learn on connect), save a job's program for the machine, and
the DNC gate (off by default; refuses while off; only a person turns it on)."""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cam import gcode
from cam.tools import RAPID_XY, RAPID_Z
from controllers import haas_api as A
from controllers.haas_model import HaasMachine
from controllers.haas_sim import HaasSim
from learn import profile as P


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    sim = HaasSim(HaasMachine(), mtc_port=0, mdc_port=0)
    app = SimpleNamespace(machines_root=tmp_path / "machines", jobs=SimpleNamespace(root=str(tmp_path / "jobs")),
                          haas_sim=sim)
    yield app, sim, tmp_path
    for w in A.watches(app).values():
        w.close()
    sim.close()


def call(app, method, path, body=None, agent=None):
    return A.handle(app, method, path, {}, body or {}, agent)


def _add(app, sim):
    code, out = call(app, "POST", "/api/haas/add", {"host": "127.0.0.1", "mtc_port": sim.mtc_port, "mdc_port": sim.mdc_port})
    assert code == 200, out
    return out


def _job(tmp: Path) -> str:
    d = tmp / "jobs" / "2026-12-21" / "plate" / "plate-201"
    d.mkdir(parents=True)
    moves = [(5, 5, 3, RAPID_XY), (5, 5, -1, 150), (25, 5, -1, 600), (25, 25, -1, 600), (25, 25, 3, RAPID_Z)]
    (d / "job.nc").write_text(gcode.write("plate-201", moves, []))
    (d / "job.json").write_text(json.dumps({"tool": "201", "stock": {"material": "6061"}}))
    ex = [{"kind": "air", "rpm": 8000}, {"kind": "ramp", "rpm": 8000},
          {"kind": "cut", "rpm": 8000, "ap_mm": 1, "ae": 1.0, "feed": 600}, {"kind": "cut", "rpm": 8000, "ap_mm": 1, "ae": 1.0, "feed": 600},
          {"kind": "lift", "rpm": 8000}]
    (d / "explain.json").write_text(json.dumps({"segments": ex}))
    return "2026-12-21/plate/plate-201"


def test_probe_reports_and_names_settings(env):
    app, sim, _ = env
    code, out = call(app, "POST", "/api/haas/probe", {"host": "127.0.0.1", "mtc_port": sim.mtc_port, "mdc_port": sim.mdc_port})
    assert code == 200 and out["ok"] and out["identity"]["model"] == "VF-2"
    code, out = call(app, "POST", "/api/haas/probe", {"host": "127.0.0.1", "mtc_port": 9, "mdc_port": 9, "timeout": 0.5})
    assert code == 200 and not out["ok"] and "Setting 143" in out["message"]


def test_add_learns_on_connect_and_remembers(env):
    app, sim, tmp = env
    assert call(app, "POST", "/api/haas/add", {"host": "127.0.0.1"}, agent="bot")[0] == 403
    out = _add(app, sim)
    mid = out["machine"]
    assert mid == "haas-vf-2" and out["units"] == "inch" and out["tools"] == 8
    prof = P.load_profile(mid, app.machines_root)
    assert prof["kind"] == "mill" and prof["params"]["spindle_max_rpm"]["value"] == 8100
    assert (app.machines_root / mid / "control.json").exists()
    link = json.loads((app.machines_root / mid / "haas.json").read_text())
    assert link["dnc_enabled"] is False
    st = json.loads((tmp / "settings.json").read_text())
    assert st["machines"][0]["connection"] == {"kind": "haas", "host": "127.0.0.1"}
    assert (app.machines_root / mid / "programs" / "O01234.cut.json").exists()  # the simulator's program


def test_adding_the_same_haas_again_reuses_its_machine(env):
    app, sim, tmp = env
    first = _add(app, sim)["machine"]
    again = _add(app, sim)
    assert again["machine"] == first
    assert [m["id"] for m in P.list_machines(app.machines_root) if m["id"].startswith("haas")] == [first]
    st = json.loads((tmp / "settings.json").read_text())
    assert [m["id"] for m in st["machines"]].count(first) == 1


def test_status_watches(env):
    app, sim, _ = env
    mid = _add(app, sim)["machine"]
    call(app, "GET", f"/api/haas/{mid}/status")
    for _ in range(40):
        code, st = call(app, "GET", f"/api/haas/{mid}/status")
        if st["snapshot"]:
            break
        time.sleep(0.1)
    assert st["snapshot"]["state"] in ("Run", "Idle") and st["read_only"] and st["dnc_enabled"] is False


def test_save_for_the_machine(env):
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    job = _job(tmp)
    usb = tmp / "usb"
    usb.mkdir()
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job})
    assert code == 200 and pv["filename"] == "O01001.nc" and pv["units"] == "inch"
    assert pv["tools"][0]["number"] == 2  # 6.35 mm: T2 in the control's tool table
    assert "T2 M06" in pv["text"] and "G43 H02" in pv["text"] and "G20" in pv["text"]
    assert call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb)}, agent="bot")[0] == 403
    code, out = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb)})
    assert code == 200, out
    assert (usb / "O01001.nc").read_bytes().startswith(b"%\r\nO01001")
    assert out["cut_moves"] == 2 and (app.machines_root / mid / "programs" / "O01001.cut.json").exists()
    code, again = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb)})
    assert code == 200 and again["filename"] == "O01002.nc"  # the next number
    code, err = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb), "number": 1001})
    assert code == 409 and "already there" in err["error"]
    code, err = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(tmp / "nope")})
    assert code == 409 and "folder not found" in err["error"]
    code, err = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb), "rpm": {"201": 9000}})
    assert code == 409 and "over this machine" in err["error"]


def test_streaming_is_off_and_refuses(env):
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    job = _job(tmp)
    code, err = call(app, "POST", f"/api/haas/{mid}/stream", {"job_id": job})
    assert code == 409 and err["code"] == "dnc_off"
    assert call(app, "POST", f"/api/haas/{mid}/dnc", {"enabled": True}, agent="bot")[0] == 403
    assert call(app, "POST", f"/api/haas/{mid}/stream", {"job_id": job}, agent="bot")[0] == 403
    assert call(app, "POST", f"/api/haas/{mid}/dnc", {"enabled": "yes"})[0] == 400
    code, out = call(app, "POST", f"/api/haas/{mid}/dnc", {"enabled": True})
    assert code == 200 and out["dnc_enabled"] is True
    code, err = call(app, "POST", f"/api/haas/{mid}/stream", {"job_id": job})
    assert code == 409 and "no DNC connection" in err["error"]  # on, but nothing is wired in this build
    assert any(h["evidence"].get("event") == "DNC setting" for h in P.read_history(mid, app.machines_root))


def test_unknown_machine(env):
    app, _, _ = env
    code, err = call(app, "POST", "/api/haas/nope/save", {"job_id": "x"})
    assert code == 409 and "not a Haas" in err["error"]


def test_added_haas_becomes_active_and_keeps_the_probe_from_setup(env):
    from studioapi import tester as T
    app, sim, tmp = env
    T.update_intake(app, {"instruments": ["spindle_probe", "tool_sensor"], "probing": ["probe", "tool_setter"]})
    out = _add(app, sim)
    st = json.loads((tmp / "settings.json").read_text())
    assert st["active_machine"] == out["machine"]  # the app switches to the Haas, not the simulator
    assert out["probe"]["kind"] == "probe-and-setter"
    from studioapi import probe as PB
    pub = PB.public(PB.get(out["machine"], app.machines_root), PB.kinds_for(out["machine"], app.machines_root))
    assert "sends no probe moves" in pub["if_enabled"] and "G38" not in pub["why_off"]
    assert pub["kinds"] == ["none", "spindle-probe", "tool-setter", "probe-and-setter"]  # no router BitSetter
    with pytest.raises(PB.ProbeError):
        PB.put(out["machine"], {"kind": "bitsetter"}, app.machines_root)


def test_preview_without_a_speed_still_lists_the_tools(env):
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    job = _job(tmp)
    ex = tmp / "jobs" / job / "explain.json"
    ex.write_text(json.dumps({"segments": [{"kind": "air"}] * 5}))  # a plan with no speed (router dial only)
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job})
    assert code == 200 and not pv["ok"] and "spindle speed" in pv["error"] and pv["units"] == "inch"
    assert pv["tools"] == [{"plan_tool": "201", "name": pv["tools"][0]["name"], "diameter_mm": 6.35, "rpm": None, "rpms": [], "number": None}]
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job, "rpm": {"201": 7000}})
    assert code == 200 and pv["ok"] and "S7000 M03" in pv["text"]


def test_preview_warns_when_the_plan_was_made_for_another_machine(env):
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    job = _job(tmp)
    meta = tmp / "jobs" / job / "job.json"
    meta.write_text(json.dumps({**json.loads(meta.read_text()), "name": "Steel bracket", "machine": "shapeoko-4xl"}))
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job})
    assert code == 200 and pv["made_for"] == "shapeoko-4xl" and pv["text"].splitlines()[1] == "O01001 (STEEL BRACKET)"


def test_a_haas_plans_with_the_tools_its_control_reports(env):
    from intent import toolsapi as TA
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    code, lst = TA.handle(app, "GET", "/api/tools", {"machine": [mid]}, None, None)
    assert code == 200 and lst["from_control"]
    keys = [t["key"] for t in lst["tools"]]
    assert keys == ["T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8"]  # the sim's table, nothing from the router shelf
    t1 = lst["tools"][0]
    assert t1["dia_mm"] == pytest.approx(12.7) and t1["control"]["length_mm"] == pytest.approx(102.5)
    assert "assumed" in t1["notes"] and t1["source"].startswith("read from the control")
    assert t1["name"] == "1/2 in"  # the size; the post's "(T1 1/2 IN)" does not repeat the number
    assert not any("Wood" in str(t.get("materials")) or t["kind"] == "vee" for t in lst["tools"])
    # an edit sticks; the diameter stays the control's
    code, out = TA.handle(app, "PUT", "/api/tools/T5", {"machine": [mid]}, {"kind": "drill", "flutes": 2, "dia_mm": 9.0}, None)
    assert code == 200 and out["tool"]["kind"] == "drill" and out["tool"]["dia_mm"] == pytest.approx(5.0)
    code, err = TA.handle(app, "POST", "/api/tools", {"machine": [mid]}, {"tool": {"kind": "flat", "dia_mm": 3, "flutes": 2}}, None)
    assert code == 409 and "at the control" in err["error"]
    # the shop's library is untouched
    code, shop = TA.handle(app, "GET", "/api/tools", {}, None, None)
    assert "251" in shop["library"] and "T1" not in shop["library"]


def test_haas_learn_spindle_load_runs_end_to_end_on_the_simulated_haas(env, monkeypatch):
    """B5: the passive test goes equipment -> setup (both steps checked by what OtterCNC reads) ->
    check -> approval -> read -> review -> accepted, with nothing written or moved on the Haas."""
    from learn import api as LA
    from learn import catalog as CAT
    from learn import haas_passive as HPV
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    ids = {t.id for t in CAT.for_kind("mill", P.load_profile(mid, app.machines_root)["controller"])}
    assert ids == {"haas-control", "haas-passive-load"}  # only reads on a VMC Studio cannot drive
    learn = lambda m, p, b=None, agent=None: LA.handle(app, m, f"/api/learn/{mid}/{p}", {}, b or {}, agent)  # noqa: E731
    assert learn("POST", "session/start", {"test_id": "haas-passive-load"})[0] == 200
    code, s = learn("POST", "session/confirm", {"item": "network"})
    assert code == 200 and s["phase"] == "setup"
    # nothing typed: the steps pass from what the watch reads (answering, then a cut of an OtterCNC program)
    deadline = time.time() + 60
    while time.time() < deadline:
        code, out = learn("POST", "session/step")
        if out["phase"] != "setup":
            break
        time.sleep(1.0)
    assert out["phase"] == "sim", out["steps"]
    code, out = learn("POST", "session/step")
    assert out["phase"] == "approval" and out["sim"]["ok"] and out["sim"]["kind"] == "read"
    assert learn("POST", "session/run", {"mode": "sim"})[0] == 409  # nothing to simulate: a read
    learn("POST", "session/approve", {"by": "John"})
    # enough cutting for a medium-confidence fit
    w = A.watch(app, mid)
    deadline = time.time() + 90
    while time.time() < deadline and not any(f["confidence"] in ("medium", "high") for f in w.learner.fit().values()):
        time.sleep(1.0)
    code, t = learn("POST", "session/run", {"mode": "real"})
    assert code == 202, t
    for _ in range(100):  # the wizard polls the task under the machine's path
        code, task = LA.handle(app, "GET", f"/api/learn/{mid}/tasks/{t['task']}", {}, {}, None)
        if task["state"] not in ("running", "queued"):
            break
        time.sleep(0.1)
    assert task["state"] == "done", task
    code, s = learn("GET", "session")
    s = s["session"]
    assert s["phase"] == "review" and s["proposals"][0]["key"] == "cut_force_k_n_per_mm2"
    k = s["proposals"][0]["after"]["value"]
    assert "6061|T1" in k  # the key plans for this Haas use (its control's T1)
    code, done = learn("POST", "accept", {"keys": ["cut_force_k_n_per_mm2"], "by": "John"})
    assert code == 200
    assert P.load_profile(mid, app.machines_root)["params"]["cut_force_k_n_per_mm2"]["value"]["6061|T1"] == k["6061|T1"]


def test_t_numbers_are_checked_against_the_control_tool_table(env):
    """haas N2: a 1/4 in path on the 1/2 in T1, or on a T with no length offset, is refused before saving."""
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    job = _job(tmp)
    usb = tmp / "usb"
    usb.mkdir()
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job, "tool_map": {"201": 1}})
    assert code == 200 and not pv["ok"] and "T1 on the control is 1/2 in" in pv["error"] and "1/4 in" in pv["error"]
    code, err = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb), "tool_map": {"201": 1}})
    assert code == 409 and "T1 on the control" in err["error"] and not list(usb.iterdir())
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job, "tool_map": {"201": 9}})  # the sim has T1 to T8
    assert not pv["ok"] and "T9 is not in the control's tool table" in pv["error"]
    ctl = app.machines_root / mid / "control.json"
    c = json.loads(ctl.read_text())
    c["tool_table"]["2"]["length_mm"] = 0.0
    ctl.write_text(json.dumps(c))
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job})
    assert not pv["ok"] and "T2 has no length offset" in pv["error"]


def test_programs_join_in_the_plan_order_not_the_folder_order(env):
    app, sim, tmp = env
    job = _job(tmp)
    base = tmp / "jobs" / "2026-12-21" / "plate"
    import shutil
    shutil.copytree(base / "plate-201", base / "plate-102")
    (base / "programs.json").write_text(json.dumps({"order": ["plate-201", "plate-102"]}))
    assert [d.name for d in A._job_dirs(app, job)] == ["plate-201", "plate-102"]
    (base / "programs.json").unlink()
    assert [d.name for d in A._job_dirs(app, job)] == ["plate-102", "plate-201"]


def test_a_haas_address_and_ports_can_be_changed_and_must_answer(env):
    """haas N4: edit host or ports after adding; the new ones are checked; the watch follows them."""
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    assert _add(app, sim)["updated"] is True
    call(app, "GET", f"/api/haas/{mid}/status")
    old = A.watches(app)[mid]
    b = {"host": "127.0.0.1", "mtc_port": 9, "mdc_port": 9}
    assert call(app, "POST", f"/api/haas/{mid}/link", b, agent="bot")[0] == 403
    code, err = call(app, "POST", f"/api/haas/{mid}/link", b)
    assert code == 409 and ("did not answer" in err["error"] or "Setting 143" in err["error"])
    assert json.loads((app.machines_root / mid / "haas.json").read_text())["mtc_port"] == sim.mtc_port
    code, out = call(app, "POST", f"/api/haas/{mid}/link", {"host": "localhost", "mtc_port": sim.mtc_port, "mdc_port": sim.mdc_port})
    assert code == 200 and out["found"]["mtconnect"] and out["host"] == "localhost"
    assert json.loads((app.machines_root / mid / "haas.json").read_text())["host"] == "localhost"
    assert mid not in A.watches(app) and old._stop.is_set()
    st = json.loads((tmp / "settings.json").read_text())
    assert next(m for m in st["machines"] if m["id"] == mid)["connection"]["host"] == "localhost"


def test_read_the_haas_control_writes_nothing_before_review(env):
    """hunt2 haas N5: the Read step of 'Read the Haas control' only reads; Reject leaves the profile
    and its history exactly as they were, and Accept is what writes."""
    from learn import api as LA
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    learn = lambda m, p, b=None: LA.handle(app, m, f"/api/learn/{mid}/{p}", {}, b or {}, None)  # noqa: E731
    hist = lambda: P.machine_dir(mid, app.machines_root).joinpath("history.jsonl").read_text()  # noqa: E731
    before_prof, before_hist = P.load_profile(mid, app.machines_root), hist()
    assert learn("POST", "session/start", {"test_id": "haas-control"})[0] == 200
    learn("POST", "session/confirm", {"item": "network"})
    for _ in range(30):
        code, out = learn("POST", "session/step")
        if out["phase"] != "setup":
            break
        time.sleep(0.5)
    code, out = learn("POST", "session/step")
    assert out["phase"] == "approval", out
    learn("POST", "session/approve", {"by": "John"})
    code, t = learn("POST", "session/run", {"mode": "real"})
    assert code == 202, t
    for _ in range(100):
        code, task = LA.handle(app, "GET", f"/api/learn/tasks/{t['task']}", {}, {}, None)
        if task["state"] != "running":
            break
        time.sleep(0.1)
    assert task["state"] == "done", task
    assert learn("GET", "session")[1]["session"]["phase"] == "review"
    assert hist() == before_hist and P.load_profile(mid, app.machines_root)["params"] == before_prof["params"]
    learn("POST", "reject", {"by": "John"})
    assert hist() == before_hist


def test_spindle_load_says_when_the_cuts_are_too_light():
    """hunt2 haas N6: 234 light samples are an end state, not 'run more programs'."""
    from learn import haas_learn as HL
    from learn.analyses import NoData
    fit = {"6061|T2": {"n": 234, "confidence": "low", "kc_n_mm2": -899.0, "too_light": True, "signal_pct": 0.3,
                       "why": "cut load 0.3 % above idle: too light for spindle load to resolve"}}
    with pytest.raises(NoData) as e:
        HL.haas_passive({"fit": fit}, {})
    msg = str(e.value)
    assert "0.3 %" in msg and "will not change" in msg and "abort" in msg and "run more" not in msg
    few = {"6061|T2": {"n": 5, "confidence": "low", "kc_n_mm2": 700.0, "too_light": False, "why": "5 samples"}}
    with pytest.raises(NoData, match="run more"):
        HL.haas_passive({"fit": few}, {})


def test_optional_stop_between_tools_is_on_by_default_and_can_be_turned_off(env, monkeypatch):
    app, sim, tmp = env
    monkeypatch.setenv("STUDIO_DATA_ROOT", str(tmp / "data"))
    mid = _add(app, sim)["machine"]
    job = _job(tmp)
    base = tmp / "jobs" / "2026-12-21" / "plate"
    import shutil
    shutil.copytree(base / "plate-201", base / "plate-102")   # two tools: one tool change
    code, st = call(app, "GET", f"/api/haas/{mid}/status")
    assert code == 200 and st["optional_stop"] is True
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job})
    lines = pv["text"].splitlines()
    assert code == 200 and len(pv["tools"]) == 2
    first, second = [i for i, ln in enumerate(lines) if ln.endswith(" M06")]
    assert "M01" not in lines[:first] and "M01" in lines[first:second]   # before the change, not before the first tool
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job, "optional_stop": False})
    assert "M01" not in pv["text"].splitlines()
    assert call(app, "POST", f"/api/haas/{mid}/options", {"optional_stop": False}, agent="bot")[0] == 403
    assert call(app, "POST", f"/api/haas/{mid}/options", {"optional_stop": "no"})[0] == 400
    assert call(app, "POST", f"/api/haas/{mid}/options", {"optional_stop": False}) == (200, {"optional_stop": False})
    assert call(app, "GET", f"/api/haas/{mid}/status")[1]["optional_stop"] is False
    assert "M01" not in call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job})[1]["text"].splitlines()


def test_programs_have_a_folder_before_the_person_picks_one(env, monkeypatch):
    app, sim, tmp = env
    monkeypatch.setenv("STUDIO_DATA_ROOT", str(tmp / "data"))
    mid = _add(app, sim)["machine"]
    code, st = call(app, "GET", f"/api/haas/{mid}/status")
    want = tmp / "data" / "Haas programs" / mid
    assert st["save_folder"] == st["default_folder"] == str(want) and want.is_dir()
    job = _job(tmp)
    code, out = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": st["save_folder"]})
    assert code == 200 and (want / "O01001.nc").exists()
    usb = tmp / "usb"
    usb.mkdir()
    assert call(app, "POST", f"/api/haas/{mid}/folder", {"folder": str(usb)})[0] == 200
    st = call(app, "GET", f"/api/haas/{mid}/status")[1]
    assert st["save_folder"] == str(usb) and st["default_folder"] == str(want)


def test_program_units_follow_the_shop_until_the_control_is_read(monkeypatch):
    """an inch shop with a Haas not read yet gets an inch program; the control's Setting 9 wins once read"""
    from studioapi import settings as S
    monkeypatch.setattr(S, "load", lambda app: {"units": "in"})
    assert A._units({}, {}, app=object()) == "inch"
    assert A._units({}, {"units": "mm"}, app=object()) == "mm", "the control's own units win"
    assert A._units({"units": "mm"}, {}, app=object()) == "mm", "what Cut asked for wins"
    monkeypatch.setattr(S, "load", lambda app: {"units": "mm"})
    assert A._units({}, {}, app=object()) == "mm"
