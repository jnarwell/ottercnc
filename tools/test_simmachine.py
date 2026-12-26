"""simmachine: the one simulator built from any machine profile (docs/machines/PROCESS.md): presets in,
error models by drive type, the controller registry, instruments by geometry, tool changer and rotary,
and the server side of picking a simulated machine."""
import json
import time

import pytest

import service
from probetest import ProbeRun
from service import MachineService, move_line
from policy import Limits, Policy
from simmachine import api, build, controllers, drives, spec as S
from simmachine.firmmech import MechFirmware
from simmachine.layout import layout_for


@pytest.fixture(autouse=True)
def keep_process_constants():
    """apply_process() points service.TRAVEL_MM / STEP_MM at the simulated machine: put them back."""
    t, st = dict(service.TRAVEL_MM), dict(service.STEP_MM)
    yield
    service.TRAVEL_MM.clear()
    service.TRAVEL_MM.update(t)
    service.STEP_MM.clear()
    service.STEP_MM.update(st)


@pytest.fixture
def wired(monkeypatch):
    monkeypatch.setattr(service, "_SIM_PROBE", True)


def _machine(b, tmp):
    build.apply_process(b)
    svc = MachineService(lambda: b.grbl, tmp)
    svc.connect()
    out = svc.home()
    return svc, out["box"]


def _close(svc):
    if svc.wd is not None:
        svc.wd.stop()
    if svc.link is not None:
        svc.link.close()


def _goto(svc, target):
    link = svc.link
    link.policy = Policy(Limits(max_step_mm=50.0, max_excursion_mm=3000.0, max_feed=3000.0, axes=frozenset("XYZ")))
    try:
        for axis in "XYZ" if target[2] < link.wait_idle().mpos[2] else "ZXY":
            i = "XYZ".index(axis)
            d = target[i] - link.wait_idle().mpos[i]
            while abs(d) > 1e-6:
                part = max(-50.0, min(50.0, d))
                link.send(move_line(axis, part, 3000.0))
                link.wait_idle(timeout=60)
                d -= part
    finally:
        link.policy = svc.jog_policy


# ---------------------------------------------------------------- presets and specs
def test_every_library_preset_and_option_builds():
    ids = [p["id"] for p in S.presets()]
    assert "haas-vf-2" in ids and "shapeoko-4-xl" in ids and "haas-vf-3" in ids  # options count too
    for mid in ids:
        b = build.bench_for(mid)
        sp = b.machine
        assert set(sp.travel) == set("XYZ") and all(v > 0 for v in sp.travel.values()), mid
        h = b.hint()
        for k in ("dial_y", "dial_x", "gauge_y", "gauge_x"):
            for v, a in zip(h[k]["tip"] + h[k]["pin"], "XYXY"):
                assert -sp.travel[a] + 2 < v < -1, (mid, k, h[k])
        x0, y0, x1, y1 = h["plate"]["box"]
        assert -sp.travel["X"] < x0 < x1 < 0 and -sp.travel["Y"] < y0 < y1 < 0, mid
        assert -sp.travel["Z"] < h["plate"]["top_z"] < 0 and -sp.travel["Z"] < h["sensor"]["top_z"] < 0, mid


def test_spec_reads_travel_and_marks_what_has_no_source():
    sp = S.spec_for("haas-vf-2")
    assert sp.travel == {"X": 762.0, "Y": 406.0, "Z": 508.0} and sp.kind == "mill" and sp.family == "haas_ngc"
    rows = {r["term"]: r for r in sp.provenance}
    assert "haas.co.uk" in rows["X.travel_mm"]["source"]
    assert rows["X.accel_mm_s2"]["kind"] == "vendor" and "96-8100" in rows["X.accel_mm_s2"]["source"]  # sim.axes
    assert rows["X.steps_per_mm"]["kind"] == "default"  # the template's value: used, and said so
    assert not any("no sim.drive block" in n for n in sp.notes)  # the Haas block has one since the merge
    vf3 = S.spec_for("haas-vf-3")
    assert vf3.travel["X"] == 1016.0 and vf3.model3d == "haas-vf-2"  # an option draws with its preset's model


def test_sim_block_wins_over_params_and_errors_follow_the_key_convention(tmp_path, monkeypatch):
    d = json.loads((S.LIBRARY / "longmill-mk2-30x30.json").read_text())
    d["sim"] = {"version": 1, "model3d": "longmill-mk2-30x30",
                "drive": {"X": "lead_screw", "Y": "lead_screw", "Z": "lead_screw", "motors": "stepper_open", "lead_mm": 8.0,
                          "nut": "anti_backlash"},
                "controller": {"family": "grblhal", "settings": {"$130": 800.0}, "planner_blocks": 35, "rx_buffer": 1024,
                               "opt": "VNMSL", "source": "test"},
                "errors": {"lost_motion_x_um": {"value": 42.0, "unit": "um", "source": "a forum measurement", "kind": "measured_public"},
                           "Y.trip_A_um": {"value": 5.0, "source": "s", "kind": "measured"},
                           "Y.loop.band_N": {"value": 2.0, "source": "s", "kind": "measured"},
                           "nonsense": 1}}
    lib = tmp_path / "library"
    lib.mkdir()
    (lib / "longmill-mk2-30x30.json").write_text(json.dumps(d))
    monkeypatch.setattr(S, "LIBRARY", lib)
    b = build.bench_for("longmill-mk2-30x30")
    p = b.params
    assert b.machine.travel["X"] == 800.0 and b.machine.family == "grblhal"
    assert isinstance(b.grbl, MechFirmware) and b.grbl.cfg.planner_blocks == 35 and b.grbl.cfg.rx_bytes == 1024
    X, Y = p.axis("X"), p.axis("Y")
    assert X.lost_motion_um == 42.0 and Y.lost_motion_um == 0.0  # anti-backlash nut: no public number, so 0
    assert Y.trip_A_um == 5.0 and Y.loop.band_N == 2.0
    assert X.pitch_error_um_per_m == 250.0 and X.rev_mm == 8.0
    assert X.full_step_mm == pytest.approx(0.04) and X.half_step_amp_um == pytest.approx(0.64 / 40 * 8)
    assert any(u["term"] == "nonsense" and "kept as data" in u["why"] for u in b.machine.unmodelled)
    rows = {r["term"]: r for r in b.provenance}
    assert rows["X.lost_motion_um"]["kind"] == "measured_public" and "Thomson" in rows["X.pitch_error_um_per_m"]["source"]
    assert any(m.startswith("Y.lost_motion_um") for m in b.missing)


def test_drive_types_have_their_structure_and_cited_typicals():
    lim = {"steps_per_mm": 400.0, "max_rate_mm_min": 20000.0, "accel_mm_s2": 2000.0}
    for drive in drives.DRIVES:
        for motor in drives.MOTORS:
            p, rows, missing = drives.axis_params("X", lim, 500.0, drive, motor, rev_mm=10.0)
            assert all(r["source"] for r in rows), (drive, motor)
            assert all("typical" in r["kind"] or r["kind"] for r in rows)
    bs, _, _ = drives.axis_params("X", lim, 500.0, "ball_screw", "servo", grade="C5", nut="preloaded", rev_mm=10.0)
    assert bs.lost_motion_um == 0.0 and bs.pitch_error_um_per_m == pytest.approx(60.0) and bs.periodic_amp_um == 4.0
    assert bs.follow_lag_s == pytest.approx(1 / 28.3, abs=1e-4) and bs.full_step_amp_um == 0.0
    rp, _, _ = drives.axis_params("X", lim, 500.0, "rack_pinion", "stepper_closed", rev_mm=100.0)
    assert rp.lost_motion_um == 31.0 and rp.pitch_error_um_per_m == 15.0 and rp.repeat_sigma_um > 0
    with pytest.raises(ValueError):
        drives.axis_params("X", lim, 500.0, "chain", "servo")


def test_axis_drive_periodic_pitch_and_following_lag():
    from machine_model import AxisDrive
    lim = {"steps_per_mm": 400.0, "max_rate_mm_min": 20000.0, "accel_mm_s2": 2000.0}
    p, _, _ = drives.axis_params("X", lim, 500.0, "ball_screw", "servo", grade="C5", nut="preloaded", rev_mm=10.0)
    d = AxisDrive(p)
    errs = []
    for x in (-2.5, -5.0, -7.5, -10.0, -100.0):
        d.move_to(x, 1000.0, 0.0)
        errs.append((d.carriage(0.0) - x) * 1000.0)
    assert errs[0] == pytest.approx(-4.0 + 60.0 * -2.5 / 1000, abs=1e-6)  # a quarter turn: the periodic peak
    assert errs[4] == pytest.approx(60.0 * -100 / 1000, abs=1e-6)  # whole turns: only the pitch error


# ---------------------------------------------------------------- controllers
def test_registry_families_and_stand_in():
    f = controllers.families()
    assert {"grbl11", "grblhal", "fluidnc", "haas_ngc"} <= set(f)
    b = build.bench_for("tormach-1100mx")
    assert b.machine.family == "linuxcnc" and b.controller_how == "stand-in"
    d = controllers.describe(b.machine)  # the serial path is a stand-in; the PathPilot sim runs on the network
    assert d["network"] == d["simulator"] == "controllers/sim_linuxcnc.py" and "studio-bridge" in d["stand_in_why"]


def test_plugin_controller_is_used(tmp_path, monkeypatch):
    import sys
    import types
    made = {}
    mod = types.ModuleType("controllers.sim_testfam")

    def make(spec, params, seed):
        made["spec"] = spec.id
        from simgrbl import SimGrbl
        return SimGrbl(params=params, seed=seed, banner=False)
    mod.make = make
    monkeypatch.setitem(sys.modules, "controllers.sim_testfam", mod)
    monkeypatch.setattr(controllers, "plugin", lambda fam: mod if fam == "testfam" else None)
    sp = S.spec_for("haas-vf-2")
    sp.family = "testfam"
    params, _, _ = build.params_for(sp)
    t, how = controllers.make(sp, params)
    assert made["spec"] == "haas-vf-2" and how == "controllers/sim_testfam.py"


def _idle(t, timeout=60.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        with t.lock:
            t._advance()
            if t.run is None:
                return
        time.sleep(0.05)
    raise AssertionError("still moving")


def _say(t, line: bytes, until=b"ok", timeout=10.0):
    t.write(line)
    return _lines(t, until=until, timeout=timeout)


def test_grblhal_mechanics_settings_and_probe():
    """firmsim's grblHAL dialect with the machine under it (MachineService's connect gate knows only
    Grbl 1.1's banner, so this drives the transport directly)."""
    sp = S.spec_for("shapeoko-5-pro-4x4")
    sp.family = "grblhal"
    sp.controller = {"opt": "VNMSL", "settings": {"$1": 255}}
    params, _, _ = build.params_for(sp)
    t, how = controllers.make(sp, params)
    from sim import SimBench
    b = SimBench.for_studio(grbl=t, layout=layout_for(sp.travel))
    assert isinstance(t, MechFirmware) and t.probe is b.probe
    _lines(t, until=b"[MSG", timeout=1.0)
    _say(t, b"$H\n")
    txt = b"\n".join(_say(t, b"$$\n"))
    assert b"$130=1237" in txt and b"$1=255" in txt
    assert any(x.startswith(b"[OPT:VNMSL,") for x in _say(t, b"$I\n"))
    h = b.hint()
    top = b.probe.surface_z(*h["plate"]["at"])
    x, y = h["plate"]["at"]
    _say(t, f"G53 G21 G1 Z{top + 5.0:.3f} F3000\n".encode())
    _say(t, f"G53 G21 G1 X{x:.3f} Y{y:.3f} F6000\n".encode())
    _idle(t)
    got = _say(t, b"G91 G21 G38.2 Z-10 F100\n", timeout=20.0)
    prb = [g for g in got if g.startswith(b"[PRB:")]
    assert prb and prb[0].endswith(b":1]"), got
    assert float(prb[0][5:].split(b",")[2].split(b":")[0]) == pytest.approx(top, abs=0.01)
    assert t.pos[2] < top  # stopped past the trip
    got = _say(t, b"G91 G21 G38.2 Z-1 F100\n")  # already touching: ALARM:4
    assert any(g.startswith(b"ALARM:4") for g in got)
    # the drive model is under it: after a short reversal the carriage sits inside the play band
    _say(t, b"$X\n")
    _say(t, b"G91 G21 G1 X-1 F600\n")
    _say(t, b"G91 G21 G1 X0.5 F600\n")
    _idle(t)
    ax = params.axis("X")
    lm = ax.lost_motion_um / 1000.0
    # since the merge the 5 Pro is a ball-screw machine (its sim block): the screw's lead error along the
    # travel and its once-per-turn error add to the play band
    lead = abs(t.pos[0]) * ax.pitch_error_um_per_m / 1e6 + ax.periodic_amp_um / 1000.0
    assert abs(t.carriage("X") - t.pos[0]) <= lm / 2 + lead + 0.05


# ---------------------------------------------------------------- instruments on the VF-2 (Learn's probe test)
def test_vf2_probe_test_runs_start_to_finish(tmp_path, wired):
    b = build.bench_for("haas-vf-2")
    svc, box = _machine(b, tmp_path / "runs")
    try:
        assert box["Z"][0] == pytest.approx(-506.0)
        h = b.hint()
        _goto(svc, (h["sensor"]["at"][0], h["sensor"]["at"][1], h["sensor"]["top_z"] + 10.0))

        def person(p):
            b.operator(p.text, 2.0)
            return 2.0
        s = ProbeRun(svc, tmp_path / "runs", "tool-length-sensor", ask=person).run()
        assert s["ok"], s.get("error")
        r = s["result"]
        assert sum(r["new_z"]) / 5 - sum(r["ref_z"]) / 5 == pytest.approx(2.0, abs=0.02)
    finally:
        _close(svc)


# ---------------------------------------------------------------- tool changer and rotary
def _tooled(change_s=0.3):
    sp = S.spec_for("haas-vf-2")
    sp.tool_changer = {"kind": "umbrella", "pockets": 20, "change_s": change_s, "tools": {1: 100.0, 2: 112.5}, "reference_tool": 1}
    sp.rotary = {"axis": "A", "max_rate_deg_min": 130 * 60.0, "accel_deg_s2": 720.0, "backlash_arcsec": 30.0}
    params, _, _ = build.params_for(sp)
    t, _ = controllers.make(sp, params)
    return t


def _lines(t, until=b"ok", timeout=5.0):
    out, t0 = [], time.monotonic()
    while time.monotonic() - t0 < timeout:
        line = t.readline()
        if line:
            out.append(line.strip())
            if line.strip().startswith(until) or line.startswith(b"error"):
                return out
    return out


def test_tool_change_takes_its_time_and_changes_the_probe_length():
    t = _tooled(0.3)
    from sim import SimBench
    b = SimBench.for_studio(grbl=t, layout=layout_for((762.0, 406.0, 508.0)))
    t.probe_ref = b.probe
    t.write(b"$H\n")
    _lines(t)
    t0 = time.monotonic()
    t.write(b"M6 T2\n")
    t.write(b"G91 G21 G1 X-1 F600\n")  # waits behind the change
    first = _lines(t)
    assert first[-1] == b"ok" and time.monotonic() - t0 >= 0.3  # the M6's ok, after the change time
    assert _lines(t)[-1] == b"ok"  # then the line that waited behind it
    assert t.tool == 2 and b.probe.tool_offset_mm == pytest.approx(12.5)
    st = t.tooling_state()["tool_changer"]
    assert st["changes"] == 1 and st["tool_offset_mm"] == pytest.approx(12.5)
    t.write(b"M6 T99\n")
    assert _lines(t)[-1].startswith(b"error:20")
    with pytest.raises(ValueError):
        t.tool_change(0)


def test_rotary_moves_and_reports():
    t = _tooled()
    t.write(b"$H\n")
    _lines(t)
    t.write(b"G90 G1 A90 F7800\n")
    assert _lines(t)[-1] == b"ok"
    assert t.rotary_state()["moving"] is True
    time.sleep(1.2)
    st = t.rotary_state()
    assert st["position_deg"] == pytest.approx(90.0) and not st["moving"]
    assert abs(st["actual_deg"] - 90.0) <= 30 / 3600 / 2 + 1e-5
    t.write(b"?")
    status = _lines(t, until=b"<")[-1]
    assert b"MPos:" in status and b",90.000|" in status


# ---------------------------------------------------------------- the API
class _FakeApp:
    def __init__(self, bench, tmp):
        self.sim_bench, self.sim_id, self.runs = bench, None, tmp / "runs"
        self.svc = type("S", (), {"link": None, "remote": False, "note": lambda self, m: None})()
        self.ex = type("E", (), {"state": {}})()
        self.jobs = type("J", (), {"running": lambda self: False})()
        self.cam = bench.feed
        self.twin = type("T", (), {"positions": None, "model_path": None})()


def test_api_lists_and_switches(tmp_path, monkeypatch):
    import gserve
    monkeypatch.setattr(gserve, "ROOT", tmp_path)
    app = _FakeApp(build.bench_for(None), tmp_path)
    api.attach(app, app.sim_bench)
    code, lst = api.get(app, "/api/sim/machines")
    assert code == 200 and lst["current"] == "shapeoko-4-xl"
    row = {m["id"]: m for m in lst["machines"]}
    assert row["haas-vf-2"]["family"] == "haas_ngc" and row["tormach-1100mx"]["stand_in"] is True
    code, cur = api.post(app, "/api/sim/machine", {"id": "haas-vf-2"})
    assert code == 200, cur
    assert app.sim_id == "haas-vf-2" and app.sim_holder["bench"] is app.sim_bench
    assert service.TRAVEL_MM["Z"] == 508.0 and app.sim_machine["kind"] == "mill"
    assert app.twin.model_path.name == "haas-vf-2.json"
    assert app.cam.render == app.sim_bench.render
    code, st = api.post(app, "/api/sim/tool", {"tool": 3})  # the VF-2's 20-pocket umbrella changer
    assert code == 200 and st["tool_changer"]["changing"] == 3
    code, err = api.post(app, "/api/sim/tool", {"tool": 21})
    assert code == 409 and "no pocket" in err["error"]
    code, err = api.post(app, "/api/sim/machine", {"id": "no-such"})
    assert code == 409
    app.svc.link = object()
    code, err = api.post(app, "/api/sim/machine", {"id": "shapeoko-4-xl"})
    assert code == 409 and "disconnect" in err["error"]
    if getattr(app, "haas_sim", None) is not None:
        app.haas_sim.close()


def test_api_is_simulator_only():
    class NoSim:
        pass
    assert api.get(NoSim(), "/api/sim/machines")[0] == 404
    assert api.get(NoSim(), "/api/other") is None


# ---------------------------------------------------------------- gserve --sim <id>
def test_sim_kind_parses_machine_ids():
    from gserve import _sim_kind
    assert _sim_kind(["--sim"]) == "grbl"
    assert _sim_kind(["--sim", "haas"]) == "haas"
    assert _sim_kind(["--sim", "haas-vf-2", "--port", "8881"]) == "haas-vf-2"
    assert _sim_kind([]) is None


def test_an_add_on_changer_that_needs_another_spindle_fits_it(tmp_path, monkeypatch):
    d = json.loads((S.LIBRARY / "onefinity-elite-journeyman.json").read_text())
    d["sim"] = {"options": {"atc": {"tool_changer": {
        "kind": "rack", "pockets": 4, "change_s": 10.0, "source": "test",
        "requires_spindle": {"name": "80 mm ER20 spindle", "kind": "spindle", "source": "test"}}}}}
    lib = tmp_path / "library"
    lib.mkdir()
    (lib / "onefinity-elite-journeyman.json").write_text(json.dumps(d))
    monkeypatch.setattr(S, "LIBRARY", lib)
    assert S.spec_for("onefinity-elite-journeyman").tool_changer is None
    sp = S.spec_for("onefinity-elite-journeyman", options=["atc"])
    assert sp.tool_changer["pockets"] == 4 and sp.spindle["name"] == "80 mm ER20 spindle"
    assert any("needs 80 mm ER20 spindle" in n for n in sp.notes)
    with pytest.raises(S.SpecError):
        S.spec_for("onefinity-elite-journeyman", options=["no-such"])


# ---------------------------------------------------------------- every preset, every option (integration)
TWIN_MODELS = __import__("pathlib").Path(__file__).resolve().parent / "twin" / "js" / "models"


def _builds():
    for p in S.presets():
        yield p["id"], None
        for o in sorted(S.sim_options(p["id"])):
            yield p["id"], o


@pytest.mark.parametrize("mid,opt", list(_builds()))
def test_every_preset_and_option_builds_and_reports_provenance(mid, opt, tmp_path, monkeypatch):
    import gserve
    monkeypatch.setattr(gserve, "ROOT", tmp_path)
    b = build.bench_for(mid, options=[opt] if opt else None)
    try:
        app = _FakeApp(b, tmp_path)
        app.sim_id = mid
        api.attach(app, b)
        code, cur = api.get(app, "/api/sim/machine")
        assert code == 200 and cur["id"] == mid
        assert cur["machine"]["options"] == ([opt] if opt else [])
        assert (TWIN_MODELS / f"{cur['machine']['model3d']}.js").is_file()
        assert cur["controller_sim"] in ("builtin", "stand-in") or cur["controller_sim"].startswith("controllers/sim_")
        assert cur["stand_in"] == (cur["controller_sim"] == "stand-in") and (cur["stand_in_why"] is not None) == cur["stand_in"]
        terms = {r["term"] for r in cur["errors"]}
        for a in "XYZ":
            assert {f"{a}.travel_mm", f"{a}.steps_per_mm", f"{a}.max_rate_mm_min", f"{a}.accel_mm_s2"} <= terms
        for r in cur["errors"]:
            assert r["source"] and r["kind"], r
        assert isinstance(cur["missing"], list) and isinstance(cur["declared_missing"], list)
        for u in cur["unmodelled"]:
            assert u["term"] and u["why"], u
        json.dumps(cur)
    finally:
        b.grbl.close()


def test_configure_option_size_beats_the_base_machines_settings():
    b = build.bench_for("longmill-mk2-48x30")
    assert b.machine.travel["X"] == 1270.0 and b.machine.option_of == "longmill-mk2-30x30"
    assert b.grbl.settings[130] == 1270.0  # $$ reports the 48x30, not the 30x30's $130=810
    base = build.bench_for("shapeoko-4-xl")
    assert base.grbl.settings[130] == 845.0  # the base machine's own board keeps its own $130 (not its travel)


def test_x_carve_runs_its_own_controller_simulator_through_the_core():
    from controllers.sim_grbl_xcp import XcpSim
    b = build.bench_for("x-carve-pro-4x4")
    t = b.grbl
    assert isinstance(t, XcpSim) and isinstance(t, MechFirmware) and b.controller_how == "controllers/sim_grbl_xcp.py"
    assert t.probe is b.probe
    assert any(x.startswith(b"[VER:1.1h-XCPd.20230214a:]") for x in _say(t, b"$I\n"))
    _say(t, b"$H\n")
    for _ in range(100):
        st = _say(t, b"?", until=b"<")
        if st and st[-1].startswith(b"<Idle"):
            break
        time.sleep(0.05)
    mpos = [float(v) for v in st[-1].split(b"MPos:")[1].split(b"|")[0].split(b",")]
    assert mpos == pytest.approx([-1217.2, -1217.2, -2.0], abs=0.03)  # limits.c: -max_travel + pull-off, on the step grid
    assert b"$110=7620.000" in b"\n".join(_say(t, b"$$\n"))  # the XCP's own $$ format


def test_rtsx_stock_control_is_a_stand_in_said_plainly_and_rts_ce_is_simulated():
    b = build.bench_for("onefinity-elite-journeyman")
    d = controllers.describe(b.machine)
    assert b.controller_how == "stand-in" and d["simulator"] == "controllers/sim_rtsx.py" and d["network"] is None
    assert "files" in d["stand_in_why"] and "rts-ce" in d["stand_in_why"]
    ce = build.bench_for("onefinity-elite-journeyman", options=["rts-ce"])
    assert ce.machine.family == "grblhal" and ce.controller_how == "builtin" and isinstance(ce.grbl, MechFirmware)
    atc = build.bench_for("onefinity-elite-journeyman", options=["atc"])
    assert atc.machine.spindle["name"].startswith("Redline 80 mm ER20")
    assert any("tool changer needs" in n for n in atc.machine.notes)


def test_tormach_pitch_error_applies_to_every_axis_it_names():
    sp = S.spec_for("tormach-1100mx")
    g = build.given_terms(sp)
    assert all(g[a]["pitch_error_um_per_m"]["value"] == 50.0 for a in "XYZ")
    assert {u["term"] for u in sp.unmodelled} >= {"positional_accuracy_um_per_m", "lost_motion_a_arcsec"}


def test_rotary_with_no_published_rate_gets_a_labelled_default():
    sp = S.spec_for("tormach-1100mx", options=["rotary-8in"])
    assert sp.rotary["max_rate_deg_min"] == 3000.0 and sp.rotary["backlash_arcsec"] == 0.0
    row = next(r for r in sp.provenance if r["term"] == "A.max_rate_deg_min")
    assert row["kind"] == "default" and "not published" in row["source"]
    _, _, missing = build.params_for(sp)
    assert any(m.startswith("A.max_rate_deg_min") for m in missing)
    haas = S.spec_for("haas-vf-2", options=["hrt160"])
    assert haas.rotary["max_rate_deg_min"] == 7800.0 and haas.rotary["backlash_arcsec"] == 30.0


def test_linuxcnc_machine_serves_its_pathpilot_simulator_on_the_network(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_BRIDGE_HOME", str(tmp_path / "bridge-home"))
    sp = S.spec_for("tormach-770mx", options=["atc"])
    srv, info = controllers.start_network(sp, ["--linuxcnc-port", "0"])
    try:
        assert info["module"] == "controllers/sim_linuxcnc.py" and info["port"] > 0 and len(info["pairing_code"]) >= 6
        s = srv.spec
        assert s.pockets == 12 and s.travel_in[0] == pytest.approx(356.0 / 25.4)  # the 770MX, not the 1100MX
        from controllers.linuxcnc import BridgeClient
        c = BridgeClient("127.0.0.1", srv.port, srv.token(), level="full").start()
        try:
            assert c.wait_up(5) and c.wait_frame(after=time.monotonic(), timeout=3) is not None
        finally:
            c.close()
    finally:
        srv.close()
