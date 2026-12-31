"""What people do to a machine in a real shop, on the simulated one (docs/WHAT-MACHINISTS-DO.md)."""
import threading
import time

import pytest

from jobrun import JobRefused
from test_jobrun import finished, job_lines, job_text, wait_for, zigzag
from test_prior_art_senders import air_runner, fake_svc, sim_svc  # noqa: F401


def stopped_dead(svc):
    a = svc.status()["mpos"]
    time.sleep(0.4)
    return svc.status()["mpos"] == a


def test_stop_works_from_a_feed_hold(sim_svc, tmp_path):
    """Carbide Motion (forum 30516): Stop did nothing once the job was held."""
    r = air_runner(sim_svc, tmp_path, job_text(zigzag(60, w=20.0, step=0.5)))
    r.start("air")
    assert wait_for(lambda: r.prog.get("n", 0) >= 6, 10)
    r.hold()
    assert wait_for(lambda: sim_svc.status()["state"].startswith("Hold"), 5)
    r.abort()
    assert wait_for(lambda: finished(r), 5) and r.prog["state"] == "stopped"
    assert stopped_dead(sim_svc) and not sim_svc.fakes[0].blocks
    with pytest.raises(JobRefused):
        r.resume()


def test_stop_works_during_a_jog(sim_svc):
    sim_svc.connect()
    sim_svc.unlock()
    threading.Thread(target=lambda: _quiet(lambda: sim_svc.jog("X", -10.0, 200.0)), daemon=True).start()
    assert wait_for(lambda: sim_svc.status()["state"] in ("Run", "Jog"), 5)
    sim_svc.stop("test")
    assert wait_for(lambda: sim_svc.st.busy is None, 5)
    assert stopped_dead(sim_svc) and -9.5 < sim_svc.status()["mpos"][0] < 0


def _quiet(f):
    try:
        f()
    except Exception:
        pass


def test_an_early_resume_does_not_skip_the_next_pause(sim_svc, tmp_path):
    """CNCjs #1099: a resume pressed before the pause was reached used up that pause."""
    r = air_runner(sim_svc, tmp_path, job_text(zigzag(12, w=10.0, step=1.0), pause_after=8))
    r.start("air")
    assert wait_for(lambda: r.prog.get("n", 0) >= 3, 10)
    for _ in range(3):
        r.resume()
        with pytest.raises(JobRefused):
            r.continue_()
    assert wait_for(lambda: r.prog.get("state") == "paused", 30)
    time.sleep(0.5)
    assert r.prog["state"] == "paused"
    r.continue_()
    assert wait_for(lambda: finished(r), 30) and r.prog["state"] == "done"


@pytest.mark.parametrize("state", ["Idle", "Alarm"])
def test_the_board_restarting_mid_job_ends_the_job(sim_svc, tmp_path, state):
    """Inventables 15208: power came back and the sender carried on from a wrong position. With no homing
    lock the board comes back Idle, at zero, which can look exactly like where the job began."""
    r = air_runner(sim_svc, tmp_path, job_text(zigzag(60, w=20.0, step=0.5)))
    r.start("air")
    assert wait_for(lambda: r.prog.get("n", 0) >= 8, 10)
    sim_svc.fakes[0].power_cycle(state)
    assert wait_for(lambda: finished(r), 3) and r.prog["state"] == "stopped"
    assert "RESTARTED" in (sim_svc.wd.tripped or "")
    n = len(job_lines(sim_svc.fakes[0]))
    time.sleep(0.5)
    assert len(job_lines(sim_svc.fakes[0])) == n
    assert wait_for(lambda: sim_svc.last_stop is not None, 5)
    assert sim_svc.last_stop["clean"] is False and "restarted" in sim_svc.last_stop["why_not_clean"]


def test_the_board_restarting_while_idle_forgets_home_and_zero(sim_svc):
    sim_svc.connect()
    sim_svc.unlock()
    sim_svc.home()
    sim_svc.set_work_zero("XYZ")
    sim_svc.fakes[0].power_cycle()
    assert wait_for(lambda: sim_svc.wd.tripped, 3)
    assert wait_for(lambda: sim_svc._stop_done.is_set() and sim_svc.last_stop, 5)
    sim_svc.rearm()
    assert sim_svc.box is None and sim_svc.work_zero == {"X": None, "Y": None, "Z": None}


def test_our_own_reset_is_not_taken_for_a_restart(sim_svc):
    sim_svc.connect()
    sim_svc.unlock()
    for _ in range(2):
        sim_svc.stop("test")
        assert wait_for(lambda: sim_svc.last_stop and sim_svc._stop_done.is_set(), 5)
        assert sim_svc.last_stop["clean"], sim_svc.last_stop
        sim_svc.rearm()
        time.sleep(0.3)
        assert sim_svc.wd.tripped is None


def test_every_line_is_sent_once_and_in_order(sim_svc, tmp_path):
    """UGS #1108: lines went missing when holds and overrides came in mid-stream."""
    r = air_runner(sim_svc, tmp_path, job_text(zigzag(40, w=6.0, step=0.5)))
    plan, _ = r.plan("air")
    r.start("air")
    for i in range(6):
        time.sleep(0.15)
        if finished(r):
            break
        _quiet(r.hold)
        time.sleep(0.1)
        _quiet(r.resume)
        _quiet(lambda: r.feed("-10"))
    assert wait_for(lambda: finished(r), 90) and r.prog["state"] == "done"
    assert job_lines(sim_svc.fakes[0]) == [x for x in plan.lines if x.startswith("G53")]


def test_a_job_off_the_machine_says_which_edge_and_how_far():
    from jobrun import Region, past_edge
    r = Region((-865.0, -850.0, -95.0), (-5.0, -5.0, -5.0), "homed box")
    assert past_edge((-900.0, -150.0, -21.0), (-391.0, -150.0, -15.0), r) == "35.0 mm past the left end of X: set work zero X at least that much further right"
    assert "past the bottom end of Z" in past_edge((-400, -150, -100), (-391, -150, -15), r)
    assert past_edge((-900.0, -100, -20), (0.0, -90, -10), r) == "X needs 900.0 mm and the machine has 860.0"
    assert past_edge((-400, -150, -20), (-391, -150, -15), r) == ""


@pytest.mark.parametrize("name, want", [("CON.nc", "con-file"), ("com1.tap", "com1-file"), ("console.nc", "console"), ("部品.nc", "imported")])
def test_a_program_name_windows_cannot_keep_as_a_folder(name, want):
    from studioapi.gcode import slug
    assert slug(name) == want


def test_stop_is_quick_with_a_huge_program_loaded(sim_svc, tmp_path):
    """gSender #714: with a big file on screen Stop took seconds. 120,000 lines here."""
    r = air_runner(sim_svc, tmp_path, job_text(zigzag(120_000, w=2.0, step=0.001)))
    r.start("air")
    assert wait_for(lambda: r.prog.get("n", 0) >= 5, 40)
    n, t = len(sim_svc.fakes[0].received), time.monotonic()
    r.abort()
    took = time.monotonic() - t
    assert took < 1.2 and "!" in sim_svc.fakes[0].received[n:], took     # the hold goes first, then the reset once it has slowed
    assert wait_for(lambda: finished(r), 5)
