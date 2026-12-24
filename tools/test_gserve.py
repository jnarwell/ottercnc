"""HTTP layer on the simulated bench: host check, json-only POST, connect/jog/stop,
suite catalog, file serving confined to the runs directory."""
import http.client
import json
import threading
import time

import pytest

import gserve
from service import MachineService
from sim import SimBench


@pytest.fixture
def server(tmp_path):
    bench = SimBench()
    svc = MachineService(lambda: bench.grbl, tmp_path, watchdog_period=0.05)
    app = gserve.App(svc, bench.feed, tmp_path / "runs", record=False, cal_path=None)
    (tmp_path / "runs").mkdir()
    app.start_camera()
    srv = gserve.serve(app, port=0)
    port = srv.server_address[1]
    gserve.ALLOWED_HOSTS.add(f"localhost:{port}")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    time.sleep(2.5)  # let the meter lock onto the dial
    yield port, app
    srv.shutdown()
    app.cam.stop()
    if svc.link:
        svc.disconnect()


def req(port, method, path, body=None, host=None, ctype="application/json"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": host or f"localhost:{port}"}
    data = None
    if body is not None:
        data = json.dumps(body)
        h["Content-Type"] = ctype
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    return r.status, r.read()


def test_bad_host_refused(server):
    """A web page that points its own name at this computer (DNS rebinding) is refused
    on every method, even at the app's own port."""
    port, _ = server
    for host in ("evil.example:80", f"evil.example:{port}", f"127.0.0.1.evil.example:{port}"):
        assert req(port, "GET", "/api/status", host=host)[0] == 403
        assert req(port, "GET", "/", host=host)[0] == 403
        assert req(port, "POST", "/api/stop", {}, host=host)[0] == 403
        assert req(port, "PUT", "/api/cam/doc/x", {}, host=host)[0] == 403
        assert req(port, "DELETE", "/api/cam/doc/x", host=host)[0] == 403


def test_form_post_refused(server):
    port, _ = server
    assert req(port, "POST", "/api/connect", {}, ctype="application/x-www-form-urlencoded")[0] == 415


def test_page_status_and_jog_flow(server):
    port, app = server
    assert req(port, "GET", "/")[0] == 200
    assert req(port, "POST", "/api/dial/lock", {"x": 360, "y": 360})[0] == 200
    st = json.loads(req(port, "GET", "/api/status")[1])
    assert st["camera"]["running"] and st["dial"]["locked"]
    assert req(port, "POST", "/api/connect", {})[0] == 200
    assert req(port, "POST", "/api/unlock", {})[0] == 200
    code, body = req(port, "POST", "/api/jog", {"axis": "X", "dist": 1.0, "feed": 300})
    assert code == 200 and json.loads(body)["mpos"][0] == pytest.approx(1.0)
    assert req(port, "POST", "/api/jog", {"axis": "X", "dist": 50, "feed": 300})[0] == 409
    assert req(port, "POST", "/api/stop", {})[0] == 200
    assert json.loads(req(port, "GET", "/api/status")[1])["tripped"] == "operator STOP"


def test_catalog_lists_every_suite(server):
    port, _ = server
    cat = json.loads(req(port, "GET", "/api/suites")[1])
    assert {"calibrate", "gain", "machine", "scale", "force", "extras"} <= set(cat)
    assert all(t["est_s"] > 0 or t["key"].startswith("C1") for ts in cat.values() for t in ts)


def test_files_confined_to_runs(server):
    port, _ = server
    assert req(port, "GET", "/api/file?p=../../etc/passwd")[0] == 404
    assert req(port, "GET", "/api/file?p=../gserve.py")[0] == 404


def test_unknown_suite_refused(server):
    port, _ = server
    req(port, "POST", "/api/connect", {})
    assert req(port, "POST", "/api/suite/run", {"suite": "nope"})[0] == 409


def test_gauge_is_a_suite_with_equipment(server):
    port, app = server
    cat = json.loads(req(port, "GET", "/api/suites")[1])
    assert cat["gauge"][0]["setup"].startswith("Needs:")
    assert all(t["setup"] for tests in cat.values() for t in tests)


def test_sound_suite_runs_without_a_dial_and_waits_on_prompts(server):
    """No dial in view must not block a suite that never reads it; its first step is a prompt."""
    port, app = server
    app.meter.geometry = None
    code, body = req(port, "POST", "/api/suite/run", {"suite": "sound", "setup": "Y-", "tests": ["S2-tap"]})
    assert code == 200, body
    for _ in range(50):
        st = json.loads(req(port, "GET", "/api/status")[1])
        if st.get("prompt"):
            break
        time.sleep(0.1)
    assert st.get("prompt") and "tap the SIDE of the bit" in json.dumps(st["prompt"])
    req(port, "POST", "/api/stop", {})
    for _ in range(100):
        if not (app._suite_thread and app._suite_thread.is_alive()):
            break
        time.sleep(0.1)
    code, body = req(port, "POST", "/api/suite/run", {"suite": "calibrate", "setup": "Y-"})
    assert code == 409 and b"dial not found" in body



def test_a_controller_refusal_is_409_not_500():
    """A GrblError (the controller's alarm or error:, e.g. STOP pressed during $H) is answered as
    409 with its words, not a 500 with a Python trace (the setup's Cancel during homing showed one)."""
    import inspect
    import gserve
    h = inspect.getsource(gserve)
    assert "except GrblError as exc:" in h and h.index("except GrblError as exc:") < h.index("self._json(500")
