"""Studio's gate chain on the server: Simulated (preview watched) -> Air cut -> Real cut.
The air-cut "done" record and the preview record expire on STOP, re-arm, re-home, a work-zero
change and a Restore (service epoch), so a real cut never rides on an air cut from before a
crash. Agents and the old twin keep their path: the gates are checked when require_gates."""
import pytest

from jobrun import JobRefused, JobRunner
from test_jobrun import fake_svc, finished, home_and_zero, job_text, wait_for, write_job, zigzag  # noqa: F401


def _air(r):
    r.start("air")
    assert wait_for(lambda: finished(r))
    assert r.prog["state"] == "done", r.prog


@pytest.fixture
def ready(fake_svc, tmp_path):
    jid = write_job(tmp_path / "jobs", "gate", job_text(zigzag(6)))
    home_and_zero(fake_svc)
    r = JobRunner(fake_svc, tmp_path / "jobs")
    r.load(jid)
    return fake_svc, r


def test_air_done_holds_until_something_resets_it(ready):
    svc, r = ready
    _air(r)
    assert r.status()["air_done"]
    svc.jog("X", -1.0, 500)  # a jog proves nothing new but does not undo the air cut
    assert r.status()["air_done"]


@pytest.mark.parametrize("reset", ["stop", "rearm", "rehome", "zero", "restore"])
def test_air_done_expires(ready, reset):
    svc, r = ready
    _air(r)
    assert r.status()["air_done"]
    zero = dict(svc.work_zero)
    if reset == "stop":
        svc.stop("test STOP")
    elif reset == "rearm":
        svc.stop("test STOP")
        assert wait_for(lambda: svc.status()["state"] in ("Idle", "Alarm"))
        svc.rearm()
        svc.unlock()
    elif reset == "rehome":
        svc.home()
    elif reset == "zero":
        svc.set_work_zero("XY")
    elif reset == "restore":  # the same zero put back, as Restore last does: still expired
        svc.set_work_zero_at("XYZ", (zero["X"], zero["Y"], zero["Z"]))
        assert svc.work_zero == zero
    assert not r.status()["air_done"], reset
    assert r.status()["epoch"]["why"]


def test_require_gates_air_needs_the_preview(ready):
    svc, r = ready
    with pytest.raises(JobRefused, match="preview"):
        r.start("air", require_gates=True)
    with pytest.raises(JobRefused, match="not played to its end"):
        r.mark_previewed(3.0, 10.0)
    r.mark_previewed(10.0, 10.0)
    assert r.status()["previewed"]
    r.start("air", require_gates=True)
    assert wait_for(lambda: finished(r))
    assert r.status()["air_done"]


def test_preview_expires_with_the_zero(ready):
    svc, r = ready
    r.mark_previewed(10.0, 10.0)
    svc.set_work_zero("Z")
    assert not r.status()["previewed"]
    with pytest.raises(JobRefused):
        r.start("air", require_gates=True)


def test_require_gates_real_needs_a_current_air_cut(ready):
    svc, r = ready
    with pytest.raises(JobRefused, match="air cut first"):
        r.start("real", confirm=True, require_gates=True)
    _air(r)
    svc.home()  # re-homed: the air cut no longer counts
    svc.set_work_zero_at("XYZ", tuple(-v for v in (400.0, 100.0, 60.0)))
    with pytest.raises(JobRefused, match="air cut first"):
        r.start("real", confirm=True, require_gates=True)


def test_without_require_gates_the_old_paths_are_unchanged(ready):
    svc, r = ready
    r.start("air")  # the old twin and the agent path (which checks air_done itself)
    assert wait_for(lambda: finished(r))
    r.start("real", confirm=True)
    assert wait_for(lambda: finished(r))
    assert r.prog["state"] == "done"


def test_the_page_can_say_why_200_percent_is_off(fake_svc, tmp_path):
    """The presets past a run's limit were greyed with the reason only in a hover (Jamie, build 41)."""
    r = JobRunner(fake_svc, tmp_path / "jobs")
    r.run_rates, r.run_peak = (10000.0, 10000.0, 1000.0), (1200.0, 1200.0, 700.0)
    assert r.max_override() < 200
    why = r.override_limit()
    assert f"{r.max_override()}%" in why and "Z at 700" in why and "1000" in why
    r.run_peak = (1200.0, 1200.0, 400.0)
    assert r.max_override() == 200 and r.override_limit() is None
