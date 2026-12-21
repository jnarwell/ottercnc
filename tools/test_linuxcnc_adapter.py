"""Studio's LinuxCNC adapter against a real studio-bridge process (`python -m studio_bridge serve
--fake <INI>`): the process boundary and the JSON protocol are the thing under test, so nothing
here imports studio_bridge. Plus the following-error instrument on synthetic servo data."""
import json
import math
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import servo_ferror as SF
from controllers import lcnc_api, lcnc_discover, lcnc_machines, lcnc_profile
from controllers.base import LineRefused
from controllers.linuxcnc import BridgeClient, Level, LinuxCNCController, Refused, check_mdi
from learn import profile as P

BRIDGE = Path(__file__).resolve().parents[1] / "studio-bridge"
CFG = BRIDGE / "tests" / "configs"
CONFIGS = {"sim-mm": CFG / "sim-mm" / "sim_mm.ini", "sim-inch": CFG / "sim-inch" / "sim_inch.ini",
           "gantry": CFG / "gantry" / "gantry.ini", "mesa": CFG / "mesa7i76e" / "mill.ini",
           "servo": CFG / "servo7i77" / "servo.ini",
           "pathpilot": CFG / "tmc" / "configs" / "tormach_1100-3" / "tormach_mill_base.ini"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Bridge:
    """A studio-bridge subprocess on 127.0.0.1 with its own config folder."""

    def __init__(self, tmp: Path, ini: Path, max_level: str = "full", on: bool = True) -> None:
        self.port, self.home = _free_port(), tmp / "bridge-home"
        env = {**os.environ, "PYTHONPATH": str(BRIDGE), "STUDIO_BRIDGE_HOME": str(self.home)}
        cmd = [sys.executable, "-m", "studio_bridge", "serve", "--fake", str(ini), "--host", "127.0.0.1",
               "--port", str(self.port), "--no-discovery", "--no-mdns", "--max-level", max_level]
        self.proc = subprocess.Popen(cmd + (["--fake-on"] if on else []), env=env, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True)
        end = time.monotonic() + 15
        while time.monotonic() < end:
            if lcnc_discover.probe("127.0.0.1", self.port, timeout=0.5).get("ok"):
                return
            time.sleep(0.1)
        self.stop()
        raise RuntimeError("bridge did not start: " + (self.proc.stdout.read() if self.proc.stdout else ""))

    def code(self) -> str:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/local/pair-code", timeout=3) as r:
            return json.loads(r.read())["code"]

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


@pytest.fixture
def bridge(tmp_path, request):
    b = Bridge(tmp_path, CONFIGS[getattr(request, "param", "sim-mm")])
    yield b
    b.stop()


def _client(b: Bridge, level: str = "watch") -> BridgeClient:
    tok = lcnc_discover.pair("127.0.0.1", b.port, b.code())["token"]
    c = BridgeClient("127.0.0.1", b.port, tok, level=level, rate_hz=50).start()
    assert c.wait_up(5), c.last_error
    assert c.wait_frame(timeout=3)
    return c


# ---------------------------------------------------------------- protocol + levels
def test_watch_is_the_default_and_refuses_commands(bridge):
    c = _client(bridge)
    try:
        ctl = LinuxCNCController(c)
        assert ctl.level == Level.WATCH
        st = ctl.status()
        assert st.state == "Idle" and len(st.mpos) == 3
        with pytest.raises(Refused) as e:
            ctl.feed_override(0.8)
        assert e.value.code == "level"
        with pytest.raises(Refused):
            c.request("hold", {"source": "test"})   # the bridge refuses too, not just Studio
    finally:
        c.close()


def test_bad_token_and_bad_pairing_code_are_refused(bridge):
    c = BridgeClient("127.0.0.1", bridge.port, "nope" * 8).start()
    try:
        assert not c.wait_up(3) and c.state == "auth"
    finally:
        c.close()
    with pytest.raises(lcnc_discover.PairError):
        lcnc_discover.pair("127.0.0.1", bridge.port, "000000")


def test_override_level_bounds_and_operator_yield(bridge):
    c = _client(bridge, "override")
    try:
        ctl = LinuxCNCController(c)
        assert ctl.level == Level.OVERRIDE
        with pytest.raises(Refused, match="smaller steps"):
            ctl.feed_override(0.7)   # the bridge allows 0.1 steps at override level
        for v in (0.9, 0.8, 0.7):
            ctl.feed_override(v)
        time.sleep(0.2)
        assert c.telemetry["overrides"]["feed"] == pytest.approx(0.7)
        with pytest.raises(Refused):
            ctl.feed_override(1.3)
        with pytest.raises(Refused):
            ctl.send("G0 X1")   # MDI needs full
        ctl.realtime("feed_hold")
        ctl.realtime("stop")   # an abort: the bridge drops the session to watch, Studio stops asking for more
        end = time.monotonic() + 3
        while c.level != "watch" and time.monotonic() < end:
            time.sleep(0.02)
        assert c.level == "watch" and c.want_level == "watch"
    finally:
        c.close()


def test_full_level_mdi_moves_and_policy_refuses_persistent_state(bridge):
    c = _client(bridge, "full")
    try:
        ctl = LinuxCNCController(c)
        assert ctl.level == Level.FULL
        ctl.send("G21 G90 G0 X10 Y5")
        end = time.monotonic() + 5
        while time.monotonic() < end and abs(c.telemetry["pos"]["cmd"]["X"] - 10) > 1e-6:
            time.sleep(0.05)
        assert c.telemetry["pos"]["cmd"]["X"] == pytest.approx(10.0)
        for bad in ("G10 L2 P1 X0", "G92 X0", "M101", "#100=5", "O<sub> call", "G28.1"):
            with pytest.raises(LineRefused):
                ctl.send(bad)
    finally:
        c.close()


def test_level_request_is_capped_by_the_owner_ceiling(tmp_path):
    b = Bridge(tmp_path, CONFIGS["sim-mm"], max_level="override")
    try:
        c = _client(b, "full")
        try:
            assert c.level == "override" and c.ceiling["level"] == "override"
            assert c.set_level("watch") == "watch"
        finally:
            c.close()
    finally:
        b.stop()


@pytest.mark.parametrize("bridge", ["sim-inch"], indirect=True)
def test_inch_machine_reports_mm_at_the_boundary(bridge):
    c = _client(bridge, "full")
    try:
        assert c.machine["units"]["machine"] == "inch"
        assert c.machine["axes"]["X"]["max_limit"] == pytest.approx(203.2, abs=1e-6)
        LinuxCNCController(c).send("G21 G90 G0 X25.4")
        end = time.monotonic() + 5
        while time.monotonic() < end and abs(c.telemetry["pos"]["cmd"]["X"] - 25.4) > 1e-6:
            time.sleep(0.05)
        assert c.telemetry["pos"]["cmd"]["X"] == pytest.approx(25.4, abs=1e-6)
    finally:
        c.close()


def test_survives_a_bridge_restart(tmp_path):
    b = Bridge(tmp_path, CONFIGS["sim-mm"])
    c = _client(b)
    try:
        port, home = b.port, b.home
        b.stop()
        end = time.monotonic() + 5
        while c.state == "up" and time.monotonic() < end:
            time.sleep(0.05)
        assert c.state in ("down", "connecting")
        env = {**os.environ, "PYTHONPATH": str(BRIDGE), "STUDIO_BRIDGE_HOME": str(home)}
        p2 = subprocess.Popen([sys.executable, "-m", "studio_bridge", "serve", "--fake", str(CONFIGS["sim-mm"]),
                               "--host", "127.0.0.1", "--port", str(port), "--no-discovery", "--no-mdns"],
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            assert c.wait_up(15) and c.connects == 2   # the same token still works after a restart
        finally:
            p2.terminate()
            p2.wait(5)
    finally:
        c.close()


# ---------------------------------------------------------------- capabilities + draft profile
@pytest.mark.parametrize("bridge", ["gantry"], indirect=True)
def test_gantry_capabilities_and_draft_profile(bridge):
    c = _client(bridge)
    try:
        caps = LinuxCNCController(c).caps
        assert caps.family == "linuxcnc" and caps.axes == ("X", "Y", "Z")
        assert caps.extras["gantry"] == {"Y": [1, 2]} and caps.extras["level"] == "watch"
        assert caps.extras["gui"] == "gmoccapy" and caps.backlash_comp
        d = lcnc_profile.draft_params(c.machine, "2026-12-20")
        assert d["axis_map"]["value"] == {"X": [0], "Y": [1, 2], "Z": [3]}
        assert d["max_rate_y_mm_min"]["value"] == pytest.approx(c.machine["axes"]["Y"]["max_velocity"] * 60)
        assert d["max_rate_y_mm_min"]["confidence"] == "measured"
        assert d["travel_x_mm"]["confidence"] == "estimated"
        assert all(p["source"].startswith("controller-config:linuxcnc:") for p in d.values())
    finally:
        c.close()


@pytest.mark.parametrize("name,closed", [("mesa", False), ("servo", True), ("pathpilot", False)])
def test_closed_loop_detection(tmp_path, name, closed):
    b = Bridge(tmp_path, CONFIGS[name], on=False)
    try:
        c = _client(b)
        try:
            caps = LinuxCNCController(c).caps
            assert caps.extras["closed_loop"] is closed
            assert ("following_error" in caps.extras["sensors"]) is closed
        finally:
            c.close()
    finally:
        b.stop()


# ---------------------------------------------------------------- Studio API: pair -> machine -> learn
def _app(tmp_path):
    root = tmp_path / "machines"
    root.mkdir()
    return SimpleNamespace(machines_root=root, data_root=tmp_path / "data")   # settings never touch studio-data/


@pytest.mark.parametrize("bridge", ["servo"], indirect=True)
def test_pair_creates_a_machine_with_a_config_profile_and_learns_servo_lag(bridge, tmp_path):
    app = _app(tmp_path)
    try:
        code, out = lcnc_api.handle(app, "POST", "/api/linuxcnc/pair", {},
                                    {"host": "127.0.0.1", "port": bridge.port, "code": bridge.code()}, None)
        assert code == 200, out
        mid = out["machine"]
        from studioapi import settings as S
        mine = S.load(app)["machines"]
        assert mine == [{"id": mid, "name": out["name"], "connection": {"kind": "linuxcnc", "host": "127.0.0.1",
                                                                         "port_number": bridge.port}}]
        prof = P.load_profile(mid, app.machines_root)
        assert prof["controller"].startswith("LinuxCNC") and prof["kind"] == "mill"
        assert prof["params"]["max_rate_x_mm_min"]["confidence"] == "measured"
        assert prof["params"]["ferror_limit_mm"]["value"]["X"] == pytest.approx(1.0)
        from learn import programme as PG
        ps = PG.programme_state(mid, app.machines_root)
        assert ps["tests"]["linuxcnc-config"]["status"] == "done"
        rec = {r["id"]: r for r in ps["recommended"]}
        assert rec["linuxcnc-servo-lag"]["blocked_by"] == [] and "controller-settings" not in ps["tests"]
        from learn import run as RUN
        PG.start(mid, "lost-motion-x", app.machines_root)
        with pytest.raises(RUN.RunRefused, match="not the LinuxCNC machine"):
            RUN.start(app, None, mid, "real", app.machines_root, None)
        PG.abort(mid, "test", app.machines_root)
        tok_file = lcnc_machines.tokens_dir(app.machines_root) / f"{mid}.token"
        assert tok_file.exists() and oct(tok_file.stat().st_mode & 0o777) == "0o600"
        assert "token" not in (app.machines_root / mid / "linuxcnc.json").read_text()
        # agents cannot pair, raise the level or send MDI directly
        assert lcnc_api.handle(app, "POST", f"/api/linuxcnc/{mid}/level", {}, {"level": "full"}, "bot")[0] == 403
        assert lcnc_api.handle(app, "POST", f"/api/linuxcnc/{mid}/mdi", {}, {"line": "G0 X1"}, "bot")[0] == 403
        code, st = lcnc_api.handle(app, "GET", f"/api/linuxcnc/{mid}/status", {}, None, None)
        assert code == 200 and st["caps"]["closed_loop"] and st["connection"]["level"] == "watch"
        # a person raises to full, moves the machine, and Studio records f-error meanwhile
        assert lcnc_api.handle(app, "POST", f"/api/linuxcnc/{mid}/level", {}, {"level": "full"}, None)[1]["level"] == "full"
        import threading
        rec = {}
        th = threading.Thread(target=lambda: rec.update(lcnc_api.handle(
            app, "POST", f"/api/linuxcnc/{mid}/record", {}, {"seconds": 6, "rate_hz": 200}, None)[1]))
        th.start()
        for line in ("G1 X60 F3000", "G1 X0 F6000", "G1 Y40 F2400", "G1 Y0 F4800"):
            end = time.monotonic() + 5
            while True:   # the bridge refuses MDI while the previous move runs (#5004): wait, then send
                code, r = lcnc_api.handle(app, "POST", f"/api/linuxcnc/{mid}/mdi", {}, {"line": line}, None)
                if code == 200 or r.get("code") != "busy" or time.monotonic() > end:
                    break
                time.sleep(0.02)
            assert code == 200, r
        th.join(15)
        assert len(rec["t"]) > 100
        from learn.lcnc_analyses import axis_map, servo_lag
        props = servo_lag({"sample": rec}, {"profile": prof, "source": "test", "date": "2026-12-20", "test_id": "x"})
        lag = props[0]["value"]
        assert set(lag) >= {"X", "Y"} and all(v > 0 for v in lag.values())
        am = axis_map({"sample": rec}, {"profile": prof, "source": "test", "date": "2026-12-20", "test_id": "x"})
        assert am[0]["value"] == {"X": [0], "Y": [1]}
        # LinuxCNC's own refusal (a soft limit) stays readable in Studio after the frame that carried it
        code, r = lcnc_api.handle(app, "POST", f"/api/linuxcnc/{mid}/mdi", {}, {"line": "G0 Y5000"}, None)
        end = time.monotonic() + 3
        while time.monotonic() < end:
            st = lcnc_api.handle(app, "GET", f"/api/linuxcnc/{mid}/status", {}, None, None)[1]
            if any("soft limit" in e["text"] for e in st["telemetry"]["errors"]):
                break
            time.sleep(0.05)
        time.sleep(0.5)   # several frames later
        st = lcnc_api.handle(app, "GET", f"/api/linuxcnc/{mid}/status", {}, None, None)[1]
        assert any("soft limit" in e["text"] for e in st["telemetry"]["errors"]), st["telemetry"]["errors"]
    finally:
        lcnc_machines.clients(app).close()


def test_open_loop_servo_lag_says_why():
    from learn.analyses import NoData
    from learn.lcnc_analyses import servo_lag
    t = np.linspace(0, 2, 400)
    s = {"t": list(t), "joint_pos": [[10 * math.sin(x), 0, 0] for x in t], "ferror": [[0, 0, 0]] * 400,
         "joint_axis": ["X", "Y", "Z"]}
    with pytest.raises(NoData, match="encoder"):
        servo_lag({"sample": s}, {"source": "t", "date": "2026-12-20"})


def test_learn_catalog_shows_linuxcnc_tests_only_for_linuxcnc():
    from learn import catalog as CAT
    grbl = {t.id for t in CAT.for_kind("mill", "Grbl 1.1f")}
    lcnc = {t.id for t in CAT.for_kind("mill", "LinuxCNC 2.9.4 via studio-bridge")}
    assert "linuxcnc-servo-lag" in lcnc and "linuxcnc-servo-lag" not in grbl
    assert "controller-settings" in grbl and "controller-settings" not in lcnc


def test_mdi_policy_is_independent_of_the_bridge():
    assert check_mdi("  G0 X1 (G10 in a comment is fine) ") == "G0 X1 (G10 in a comment is fine)"
    for bad in ("", "G0\nG1", "G52 X1", "M62 P1", "x" * 300):
        with pytest.raises(LineRefused):
            check_mdi(bad)


# ---------------------------------------------------------------- one-line install, end to end
@pytest.mark.skipif(not Path("/bin/sh").exists() or not any(
    (Path(d) / "curl").exists() for d in os.environ.get("PATH", "").split(os.pathsep)), reason="needs sh + curl")
def test_shared_installer_installs_a_working_bridge(tmp_path):
    import threading
    from controllers import lcnc_bundle
    srv = lcnc_bundle.make_server("127.0.0.1", 0, "127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        names = {m.name for m in __import__("tarfile").open(fileobj=__import__("io").BytesIO(
            lcnc_bundle.build_tarball())).getmembers()}
        assert "studio-bridge/studio_bridge/control.py" in names and not any("/tests/" in n for n in names)
        home = tmp_path / "home"
        home.mkdir()
        env = {"HOME": str(home), "PATH": os.environ["PATH"]}
        r = subprocess.run(["/bin/sh", "-c", f"curl -fsSL {url}/install.sh | sh -s -- --no-mdns"], env=env,
                           capture_output=True, text=True, timeout=180)
        assert r.returncode == 0, r.stdout + r.stderr
        out = subprocess.run([str(home / ".local" / "bin" / "studio-bridge"), "version"], env=env,
                             capture_output=True, text=True, timeout=30)
        assert out.returncode == 0 and "studio-bridge" in out.stdout
    finally:
        srv.shutdown()


# ---------------------------------------------------------------- following error (servo_ferror.py)
def _servo_run(c_v=0.002, c_a=1e-5, c_f=0.003, noise=1e-5, fs=1000.0, mode_hz=None, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(0, 4, 1 / fs)
    pos = 20 * np.sin(2 * np.pi * 0.5 * t)  # back and forth, 20 mm amplitude
    v = np.gradient(pos, t)
    a = np.gradient(v, t)
    e = c_v * v + c_a * a + c_f * np.sign(v) + rng.normal(0, noise, t.size)
    if mode_hz:
        e = e + 0.002 * np.sin(2 * np.pi * mode_hz * t)
    return t, pos, e


def test_fit_loop_recovers_lag_and_friction():
    t, pos, e = _servo_run()
    f = SF.fit_loop(t, pos, e)
    assert f.c_v == pytest.approx(0.002, rel=0.02)
    assert f.c_a == pytest.approx(1e-5, rel=0.1)
    assert f.c_f == pytest.approx(0.003, rel=0.05)
    assert f.r2 > 0.99


def test_load_stiffness_and_cutting_force():
    forces = [0, 10, 20, 30, 40]
    k = SF.load_stiffness(forces, [f / 52.0 for f in forces])  # X loop like the gauge: ~52 N/mm
    assert k == pytest.approx(52.0)
    air = np.full(10, 0.010)
    cut = air + 15.0 / k
    assert SF.cutting_force(cut, air, k) == pytest.approx(np.full(10, 15.0))


def test_spectrum_finds_a_low_carriage_mode_and_nyquist_guard():
    t, pos, e = _servo_run(mode_hz=21.0)
    v = np.gradient(pos, t)
    steady = np.abs(v) > 30  # fast part of each stroke
    peaks = SF.spectrum_peaks(e[steady][:1024], 1000.0, n=2)
    assert any(abs(f - 21.0) < 2.0 for f, _ in peaks)
    assert SF.nyquist_ok(21.0, 1000.0) and not SF.nyquist_ok(1218.0, 1000.0)


def test_profile_updates_carry_confidence():
    t, pos, e = _servo_run()
    up = SF.profile_updates(SF.fit_loop(t, pos, e), k_loop=52.0, modes_hz=[21.0], source="sim")
    assert up["servo_lag_s"]["conf"] == "measured"
    assert up["friction_N"]["value"] == pytest.approx(0.003 * 52, rel=0.05)
    assert up["low_modes_hz"]["conf"] == "estimated"


def test_derivatives_refuse_bad_time():
    with pytest.raises(ValueError):
        SF.derivatives([0, 1, 1, 2, 3], [0, 1, 2, 3, 4])
    assert math.isfinite(SF.fit_loop(*_servo_run(noise=0.0)[:3]).rms_mm)
