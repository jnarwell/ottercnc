"""A finished cut is in its job even when no page has the job open (found by a real assistant's run, 2026-12-30)."""
import types

import pytest

import cutrecord
import flowrules as FR
from intent import camdocs

A, B = "2026-12-30/p/Setup-1-302", "2026-12-30/p/Setup-1-201"


def doc(programs, stale=()):
    return {"version": 1, "name": "p", "units": "mm", "setups": [{"id": "s1", "stock": {"mode": "model"}, "features": [{"id": "f1", "kind": "contour", "geometry": {}}]}],
            "job": {"material": "mdf", "plan": {"ok": True, "plan_id": "P"}, "stale": list(stale), "cut": None, "log": [],
                    "setup": {"job_id": programs[0], "programs": [{"id": x} for x in programs], "plan_id": "P", "items": {"post": True}}}}


def js(pid, mode="real", state="done"):
    return {"loaded": True, "id": pid, "air_done": True, "progress": {"mode": mode, "state": state}}


@pytest.fixture
def app(tmp_path):
    notes = []
    a = types.SimpleNamespace(cam_docs_root=tmp_path, svc=types.SimpleNamespace(note=notes.append), jobs=types.SimpleNamespace(), notes=notes)
    return a


def job(app):
    return camdocs.get(app.cam_docs_root, "p")["doc"]["job"]


def test_a_cut_after_planning_twice_is_done_not_cut_again(app):
    camdocs.put(app.cam_docs_root, "p", doc([A], stale=["setup", "cut", "check"]))
    assert cutrecord.record(app, js(A)) == "p"
    st = FR.step_states({"setups": doc([A])["setups"], "job": job(app)})
    assert st["cut"] == "done" and st["setup"] == "done", st
    assert cutrecord.record(app, js(A)) is None   # once


def test_a_plan_newer_than_the_program_keeps_the_cut_stale(app):
    camdocs.put(app.cam_docs_root, "p", doc([A], stale=["plan", "setup", "cut"]))
    cutrecord.record(app, js(A))
    assert "cut" in job(app)["stale"]


def test_the_first_of_two_programs_is_still_cut_after_the_second_loads(app):
    camdocs.put(app.cam_docs_root, "p", doc([A, B]))
    app.jobs.status = lambda: js(A)
    cutrecord.install(app)
    app.jobs.before_load()
    assert FR.programs_cut(job(app)) == [A] and not FR.cut_all_done(job(app))
    app.jobs.status = lambda: js(B, "air")
    cutrecord.record(app)
    assert FR.programs_cut(job(app)) == [A]
    app.jobs.status = lambda: js(B)
    cutrecord.record(app)
    assert FR.cut_all_done(job(app))


def test_a_stopped_run_and_a_stranger_program_record_nothing(app):
    camdocs.put(app.cam_docs_root, "p", doc([A]))
    assert cutrecord.record(app, js(A, state="stopped")) is None
    assert cutrecord.record(app, js("2026-12-30/other/Setup-1")) is None
    assert job(app)["cut"] is None


def test_a_record_that_fails_never_stops_a_load(app):
    app.jobs.status = lambda: (_ for _ in ()).throw(OSError("disk"))
    cutrecord.install(app)
    app.jobs.before_load()
    assert "not written" in app.notes[0]
