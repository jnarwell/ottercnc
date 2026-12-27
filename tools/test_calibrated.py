"""A program may be saved for a machine that is only simulated or not connected, but it does not run
until that machine has been calibrated against the real one (Jamie, 2026-12-27): learn/calibrated.py."""
from __future__ import annotations

import json

import pytest

import flowrules as FR
from jobrun import JobRefused, JobRunner
from learn import calibrated as K
from learn import profile as P
from test_haas_api import _add, _job, call, env  # noqa: F401 - the fixture and its helpers


def _history(root, mid, *rows):
    d = root / mid
    d.mkdir(parents=True, exist_ok=True)
    (d / "history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


ACCEPTED = {"key": "travel_x_mm", "actor": "user", "evidence": {"test": "travel-check", "session": "s1", "approved_by": "sam"}}


@pytest.mark.parametrize("rows,ok", [
    ([], False),
    ([{"key": None, "actor": "user", "evidence": {"event": "created", "template": "router"}}], False),
    ([{**ACCEPTED, "evidence": {**ACCEPTED["evidence"], "test": "controller-settings"}}], False),  # a read
    ([{**ACCEPTED, "evidence": {"file": "preset.json"}}], False),   # typed or imported by hand
    ([ACCEPTED], True),
    ([{"key": "lost_motion_x_um", "actor": "ingest", "evidence": {"file": "2026-12-17/runs/x.json"}}], True),
])
def test_a_router_needs_one_accepted_test(tmp_path, rows, ok):
    _history(tmp_path, "m1", *rows)
    assert (K.router_why("m1", tmp_path) == "") is ok


def test_no_machine_or_unreadable_history_is_not_calibrated(tmp_path):
    assert K.router_why(None, tmp_path) and K.router_why("nobody", tmp_path)
    (tmp_path / "m1").mkdir()
    (tmp_path / "m1" / "history.jsonl").write_text("not json\n")
    assert K.router_why("m1", tmp_path)


def test_a_preset_with_someone_elses_measurements_is_not_calibrated(tmp_path):
    """The Shapeoko 4 XL preset carries measured values: they are another machine's."""
    from studioapi import library
    preset = library.get("shapeoko-4-xl") if hasattr(library, "get") else None
    text = json.dumps(preset) if preset else (P.Path(__file__).parent / "studioapi/library/shapeoko-4-xl.json").read_text()
    assert '"measured"' in text
    _history(tmp_path, "mine", {"key": None, "actor": "user", "evidence": {"event": "created from the library"}})
    assert K.router_why("mine", tmp_path)


@pytest.mark.parametrize("host,ok", [("", False), ("127.0.0.1", False), ("127.0.1.1", False), ("localhost", False),
                                     ("::1", False), ("[::1]", False), ("192.168.1.50", True), ("haas-vf2.local", True)])
def test_a_haas_needs_its_real_control_read(host, ok):
    assert (K.haas_why({"host": host}) == "") is ok
    assert K.haas_why(None)


class _Svc:
    wd = None
    class st:  # noqa: N801
        busy = None


@pytest.mark.parametrize("mode", ["air", "real"])
def test_the_runner_refuses_both_runs_until_calibrated(tmp_path, mode):
    r = JobRunner(_Svc(), tmp_path)
    r.calibration_fn = lambda: K.ROUTER_WHY
    with pytest.raises(JobRefused, match="not been calibrated"):
        r.start(mode, confirm=True)
    r.calibration_fn = lambda: ""
    with pytest.raises(Exception) as e:     # past the gate: it now stops on having no job
        r.start(mode, confirm=True)
    assert "calibrated" not in str(e.value)


def test_the_gate_says_so_on_the_page_and_to_an_assistant():
    bench = {"connected": True, "tripped": None, "busy": None, "homed": True}
    g = FR.cut_gates(bench, {"loaded": True, "not_calibrated": K.ROUTER_WHY})
    assert all(g[k]["code"] == "not_calibrated" and "travel check" in g[k]["text"] for k in ("air", "real", "real_comp"))


def _code(text):
    """The lines a control runs: no comments, no %, no O number."""
    return [s for s in text.splitlines() if s and s[0] not in "(%O"]


def test_a_simulated_haas_saves_a_program_that_ends_before_it_moves(env):  # noqa: F811
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    job, usb = _job(tmp), tmp / "usb"
    usb.mkdir()
    code, out = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb)})
    assert code == 200 and out["hold"] == K.HAAS_SIM
    text = (usb / out["filename"]).read_text()
    assert text.splitlines()[2] == "(NOT CALIBRATED - DO NOT RUN)"
    assert _code(text)[0] == "M30"
    # the real control is read: the same save is clean, and is otherwise the same program
    path = app.machines_root / mid / "control.json"
    ctl = json.loads(path.read_text())
    path.write_text(json.dumps({**ctl, "host": "192.168.1.50"}))
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job})
    assert code == 200 and pv["hold"] == "" and "NOT CALIBRATED" not in pv["text"]
    assert _code(pv["text"]) == _code(text)[1:]


def test_the_approval_card_says_it_will_not_run(env, monkeypatch):  # noqa: F811
    from agentapi import actions as AC
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    body = {"job_id": _job(tmp), "folder": str(tmp)}
    monkeypatch.setattr(AC, "_haas_body", lambda app, params: (mid, body))
    card = AC._haas_save_preview(app, {})
    assert any("NOT CALIBRATED" in x for x in card.summary) and card.detail["not_calibrated"] == K.HAAS_SIM
    assert not any("proves it out" in x for x in card.summary)


def test_an_unconnected_haas_saves_with_the_tag(env):  # noqa: F811
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    d = app.machines_root / mid
    (d / "control.json").unlink()
    link = next(p for p in d.glob("*.json") if "mtc_port" in p.read_text())
    link.unlink()
    job, usb = _job(tmp), tmp / "usb"
    usb.mkdir()
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job})
    assert not pv["ok"] and "pick the tool number" in pv["error"]    # nothing to match it against: the person says
    code, out = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb), "tool_map": {"201": 2}})
    assert code == 200, out
    assert out["hold"] == K.HAAS_UNREAD and _code((usb / out["filename"]).read_text())[0] == "M30"
