"""Audio in the app, on the simulator: status and spectrum endpoints, the synthetic router
microphone getting louder and broadband below the stock top, the governor checkbox end to end."""
import json
import threading
import time

import pytest

import gserve
from service import MachineService
from sim import SimBench
from simaudio import SimAudio
from test_gserve import req
from test_jobrun import job_text, wait_for, write_job, zigzag


def make_app(tmp_path, with_audio=True):
    bench = SimBench(realistic=True)
    svc = MachineService(lambda: bench.grbl, tmp_path, watchdog_period=0.05)
    (tmp_path / "runs").mkdir(exist_ok=True)
    app = gserve.App(svc, bench.feed, tmp_path / "runs", record=False, cal_path=None, jobs_root=tmp_path / "jobs")
    if with_audio:
        app.attach_audio(SimAudio(app.sim_audio_context, flac=False))
    return app, svc


@pytest.fixture
def server(tmp_path):
    app, svc = make_app(tmp_path)
    app.start_camera()
    app.start_audio(tmp_path / "rec" / "audio")
    srv = gserve.serve(app, port=0)
    port = srv.server_address[1]
    gserve.ALLOWED_HOSTS.add(f"localhost:{port}")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield port, app, tmp_path
    srv.shutdown()
    if app.jobs.running():
        app.jobs.abort("test teardown")
        wait_for(lambda: not app.jobs.running(), 5)
    app.cam.stop()
    app.audio.stop()
    if svc.link:
        svc.disconnect()


def get(port, path):
    code, body = req(port, "GET", path)
    return code, json.loads(body)


def test_status_and_spectrum(server):
    port, app, _ = server
    assert wait_for(lambda: (app.audio.latest() or {}).get("rms_db") is not None, 5)
    code, a = get(port, "/api/audio/status")
    assert code == 200 and a["available"] and a["device"] == "simulated router microphone"
    assert a["level_db"] < -30  # spindle off, machine still: room noise
    code, s = get(port, "/api/audio/spectrum")
    assert code == 200 and len(s["db"]) == len(s["f"]) > 50
    st = get(port, "/api/status")[1]
    assert st["audio"]["available"] and "governor" in st["audio"]


def test_no_audio_app_says_so(tmp_path):
    app, svc = make_app(tmp_path, with_audio=False)
    srv = gserve.serve(app, port=0)
    port = srv.server_address[1]
    gserve.ALLOWED_HOSTS.add(f"localhost:{port}")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        st = get(port, "/api/status")[1]
        assert st["audio"]["available"] is False
        assert get(port, "/api/audio/spectrum")[0] == 503
    finally:
        srv.shutdown()


def test_config_sets_flutes_and_rpm(server):
    port, app, _ = server
    code, _ = req(port, "POST", "/api/audio/config", {"flutes": 1, "rpm": 24000})
    assert code == 200 and app.audio.flutes == 1 and app.audio.rpm_hint == 24000
    assert req(port, "POST", "/api/audio/config", {"flutes": 9})[0] == 409
    assert req(port, "POST", "/api/audio/config", {"rpm": 500})[0] == 409
    code, _ = req(port, "POST", "/api/audio/config", {"rpm": None})
    assert code == 200 and app.audio.rpm_hint is None


def setup_machine(port, app, tmp_path, n=400):
    jid = write_job(tmp_path / "jobs", "gov", job_text(zigzag(n, w=5.0, step=0.2)))
    for p in ("/api/connect", "/api/unlock", "/api/home"):
        assert req(port, "POST", p, {})[0] == 200, p
    app.svc.work_zero = {"X": -30.0, "Y": -150.0, "Z": -20.0}
    assert req(port, "POST", "/api/job/load", {"id": jid})[0] == 200
    return jid


def test_cut_is_louder_and_broadband_below_the_stock_top_and_the_governor_steps_down(server):
    port, app, tmp_path = server
    setup_machine(port, app, tmp_path)
    code, body = req(port, "POST", "/api/job/run", {"mode": "real", "confirm": True, "gov": "yes"})
    assert code == 409  # gov must be a boolean
    code, body = req(port, "POST", "/api/job/run", {"mode": "real", "confirm": True, "gov": True, "gov_db": -15})
    assert code == 200, body
    quiet = []
    assert wait_for(lambda: (quiet.append(app.audio.latest()) or app.audio.health()["sim"]["depth"] == 0), 5)
    assert wait_for(lambda: app.audio.health()["sim"]["depth"] > 0.3, 30)  # plunged
    time.sleep(1.0)
    cut = app.audio.latest()
    assert cut["broadband_db"] > quiet[-1]["broadband_db"] + 15
    assert cut["spindle_hz"] == pytest.approx(10000 / 60 * (1 - 0.03 * 0.5), rel=0.01)
    assert wait_for(lambda: app.jobs.feed_req < 100, 10)  # chatter in the sim: governor stepped down
    st = get(port, "/api/status")[1]
    gov = st["job"]["governor"]
    assert gov["active"] and gov["events"][0]["from"] == 100 and gov["events"][0]["to"] == 90
    assert st["job"]["feed_operator"] == 100
    assert app.jobs.feed_req >= 50
    notes = (app.svc.session_dir / "serial-raw.jsonl").read_text()
    assert "GOVERNOR feed 100% -> 90%" in notes
    assert req(port, "POST", "/api/job/abort", {})[0] == 200
