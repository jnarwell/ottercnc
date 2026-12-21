"""Approval cards are refused when they could never run (audit 1, C4), and job cards carry the path."""
from types import SimpleNamespace

import pytest

from agentapi.actions import PREVIEW_POINTS, job_path_preview
from agentapi.approvals import ApprovalError, refuse_unready

READY = {"tripped": None, "alarm": None, "homed": True}


def test_tripped_refuses_everything():
    for action in ("home", "unlock", "jog", "job.run"):
        with pytest.raises(ApprovalError, match="watchdog is tripped"):
            refuse_unready(action, {**READY, "tripped": "limit"})


def test_alarm_and_unhomed_only_allow_home_and_unlock():
    for action in ("jog", "move", "demo", "job.run", "job.continue", "motion.resume"):
        with pytest.raises(ApprovalError, match="alarm"):
            refuse_unready(action, {**READY, "alarm": "ALARM:1"})
        with pytest.raises(ApprovalError, match="not homed"):
            refuse_unready(action, {**READY, "homed": False})
    for action in ("home", "unlock"):
        refuse_unready(action, {**READY, "alarm": "ALARM:1", "homed": False})
    refuse_unready("job.run", READY)


def _plan(n):
    steps = [SimpleNamespace(kind="move", target=(float(i), 0.0, -1.0 if i % 50 else 5.0), feed=900)
             for i in range(n)]
    return SimpleNamespace(steps=tuple(steps + [SimpleNamespace(kind="pause", target=None, feed=0)]))


def test_job_path_preview_is_downsampled_and_keeps_z_changes():
    small = job_path_preview(_plan(40))
    assert len(small) == 40 and small[0] == [0.0, 0.0, 5.0, 900]
    big = job_path_preview(_plan(20000))
    assert len(big) <= PREVIEW_POINTS + 1 and big[-1][0] == 19999.0
    xs = [p[0] for p in big]
    assert xs == sorted(xs)


def test_simulation_times_are_reported_apart():
    from agentapi.simulate import timing
    fast = timing({"speed": 40, "sim_s": 202.0, "starved_idle_s": 70.0, "est_s_runner": 124, "wall_s": 5.1})
    assert fast["model_s"] == 132.0 and not fast["starvation_counted"] and fast["runner_est_s"] == 124
    assert fast["model_vs_runner"] == 1.06 and fast["wall_s"] == 5.1
    real = timing({"speed": 1, "sim_s": 130.0, "starved_idle_s": 2.0, "est_s_runner": 124, "wall_s": 130})
    assert real["model_s"] == 130.0 and real["starvation_counted"]
