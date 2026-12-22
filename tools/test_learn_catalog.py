import json
from pathlib import Path

import pytest

from learn import analyses, catalog, checks
from learn.profile import KEYS

REPO = Path(__file__).resolve().parent.parent


def test_catalog_is_complete():
    assert catalog.problems() == []
    for t in catalog.TESTS:
        assert t.equipment and t.setup and t.measures, t.id
        assert all(k in KEYS for k in t.measures), t.id
        assert t.analysis in analyses.ANALYSES, t.id
        assert t.builder, t.id
        d = catalog.to_dict(t)
        assert d["equipment"][0]["label"] and d["setup"][0]["illustration"]


def test_every_profile_key_has_a_test():
    measured = {k for t in catalog.TESTS for k in t.measures}
    assert measured >= set(KEYS) - {"spindle_flutes_default"}  # a preference, set by the user


def test_lessons_are_setup_checks():
    for t in catalog.TESTS:
        ids = {s.check.id for s in t.setup if s.check}
        if "dial_indicator" in t.equipment:
            assert "plunger_axis" in ids, t.id  # 12-19: a dial destroyed by an off-axis Z load
        elif "force_gauge" in t.equipment:
            # the same along-its-own-axis rule, in the gauge's words (hunt M7), just as critical
            assert "gauge_axis" in ids, t.id
        if {"dial_indicator", "force_gauge"} & set(t.equipment) and any(
                s.illustration.startswith(("dial.mount", "gauge.mount")) for s in t.setup):
            # placing the instrument is a person's word (hunt M8); the keep-out check stays beside it
            assert ({"dial_placed", "gauge_placed"} & ids) and "keep_out" in ids, t.id
        if "microphone" in t.equipment:
            assert {"mic_not_clipping", "mic_gain_set"} <= ids, t.id  # 12-19: chatter map clipped at dials 5-6
        if t.cuts_metal:
            assert {"plate_thickness", "keep_out", "air_cut_first", "homed"} <= ids, t.id
    assert checks.PLUNGER_AXIS.critical and "off-axis" in checks.PLUNGER_AXIS.lesson
    assert checks.GAUGE_AXIS.critical and checks.GAUGE_AXIS.kind == "confirm" and "off-axis" in checks.GAUGE_AXIS.lesson
    assert "dial" not in (checks.GAUGE_AXIS.text + checks.GAUGE_AXIS.lesson).lower()
    assert checks.DIAL_PLACED.critical and checks.GAUGE_PLACED.critical


def test_dial_threshold_matches_the_reader():
    import dialmeter
    assert checks.DIAL_MIN_CONF == dialmeter.MIN_CONF


def test_checks_evaluate():
    assert checks.evaluate(checks.HOMED, {}).status == "pending"
    assert checks.evaluate(checks.HOMED, {"homed": True}).status == "pass"
    assert checks.evaluate(checks.MIC_NOT_CLIPPING, {"mic_peak": 1.0}).status == "fail"
    assert checks.evaluate(checks.MIC_NOT_CLIPPING, {"mic_peak": 0.5}).status == "pass"
    assert checks.evaluate(checks.PLATE_THICKNESS, entered=3.01).status == "pass"
    assert checks.evaluate(checks.PLATE_THICKNESS, entered=0.2).status == "fail"
    assert checks.evaluate(checks.PLATE_THICKNESS, entered="x").status == "fail"
    assert checks.evaluate(checks.PLUNGER_AXIS).status == "pending"
    assert checks.evaluate(checks.PLUNGER_AXIS, confirmed_by=" ").status == "pending"
    assert checks.evaluate(checks.PLUNGER_AXIS, confirmed_by="Jamie").status == "pass"


@pytest.mark.parametrize("tid", ["lost-motion-y", "lost-motion-x", "scale-y", "spindle-speed", "tap-test",
                                 "motion-timing", "deflection-tool"])
def test_suite_builders_pass_the_existing_preflight(tid):
    r = catalog.plan_check(tid)
    assert r["ok"], r
    assert r["plans"] and r["est_s"] > 0


def test_lost_motion_builds_the_existing_suite_tests():
    keys = [t.key for t in catalog.build("lost-motion-x")["tests"]]
    assert keys == ["M1-repeat-X+", "M2-reversal-X+"]
    keys = [t.key for t in catalog.build("lost-motion-y", {"with_gain": True})["tests"]]
    assert keys == ["G1-gain-shim", "M1-repeat", "M2-reversal"]


def test_job_builders_need_a_measured_plate(tmp_path):
    with pytest.raises(ValueError):
        catalog.build("chatter-map", {"out": tmp_path / "c"})
    r = catalog.plan_check("chatter-map", {"out": tmp_path / "c", "plate_thickness_mm": 3.01})
    assert r["ok"] and (tmp_path / "c" / "job.nc").exists()
    meta = catalog.build("chatter-map", {"out": tmp_path / "d", "plate_thickness_mm": 3.01})["meta"]
    assert meta["depth"] == pytest.approx(2.0)  # 3.01 - 0.8 capped at 2.0
    assert catalog.plan_check("blind-matrix", {"out": tmp_path / "m", "plate_thickness_mm": 3.0})["runs"] == 8


# ---- analyses on recordings shaped like the real ones ------------------------------------------------
def test_lost_motion_from_reversal_summary_and_gain():
    s = {"M2-reversal": {"metrics": {"lost_motion_um": -3.3, "in_um": [1.0] * 10, "out_um": [4.3] * 10,
                                     "sigma_in_um": 0.3, "sigma_out_um": 0.3}}}
    p = analyses.run("lost_motion_y", {"summaries": s}, {"source": "r"})[0]
    assert p["key"] == "lost_motion_y_um" and p["value"] == 3.3 and p["confidence"] == "measured"
    s["G1-gain-shim"] = {"calibration": {"um_per_div": 13.97}}
    p = analyses.run("lost_motion_y", {"summaries": s}, {"source": "r"})[0]
    assert p["value"] == pytest.approx(3.3 * 1.1, abs=0.01)
    with pytest.raises(analyses.NoData):
        analyses.run("lost_motion_x", {"summaries": s}, {})


def test_controller_settings_from_text():
    txt = "$100=40.000\n$101=40.000\n$102=200.000\n$110=10000.000\n$120=500.000\n$131=850.000\nok"
    props = {p["key"]: p for p in analyses.run("controller_settings", {"text": txt}, {"source": "$$"})}
    assert props["max_rate_x_mm_min"]["confidence"] == "measured"
    assert props["steps_per_mm_z"]["value"] == 200.0 and props["steps_per_mm_z"]["confidence"] == "estimated"
    assert props["travel_y_mm"]["confidence"] == "estimated"


def test_stiffness_skips_seating_and_half_load():
    summ = {"cycles": [{"name": "cycle 1", "stiffness_N_per_um": 0.060}, {"name": "cycle 2", "stiffness_N_per_um": 0.052},
                       {"name": "cycle 3 + hold", "stiffness_N_per_um": 0.050},
                       {"name": "half load", "stiffness_N_per_um": 0.030}]}
    p = analyses.run("stiffness_x", {"summary": summ}, {})[0]
    assert p["value"] == pytest.approx(51.0)


def test_tap_lines_above_tooth_pass():
    seg = [{"label": "tap bit", "peak": 1.0, "taps": 15,
            "modes": [{"hz": 237.3, "seen_in": 19}, {"hz": 1215.8, "seen_in": 11}, {"hz": 4918.2, "seen_in": 3},
                      {"hz": 4838.4, "seen_in": 3}, {"hz": 1789.7, "seen_in": 2}]},
           {"label": "tap router body", "taps": 12, "modes": [{"hz": 238.0, "seen_in": 19}, {"hz": 1219.8, "seen_in": 6}]}]
    ctx = {"profile": {"params": {"spindle_dial_rpm": {"value": {"1": 10913.0}}, "spindle_flutes_default": {"value": 2}}}}
    p = analyses.run("tap", {"segments": seg}, ctx)[0]
    assert p["value"] == [pytest.approx(1217.8), pytest.approx(4878.3)]
    assert "clipped" in p["note"]


def test_blind_matrix_recovers_the_dial_lost_motion():
    from learn.ingest import parse_matrix
    cells = parse_matrix((REPO / "jobs/2026-12-19/RUN.md").read_text())
    assert len(cells) == 16
    p = analyses.run("blind_matrix", {"cells": cells}, {})[0]
    assert 120 < p["value"] < 145  # RUN.md: zero crossing at 132 um; the dial read 129


def test_cut_k_needs_wander_then_fits_it():
    sound = [{"slot": i, "rpm_air": 10900.0 + 10 * i, "onset_hz": h} for i, h in
             enumerate([3697, 3735, 3706, None, 3712], 1)]
    ctx = {"profile": {"params": {"stiffness_x_n_per_mm": {"value": 52.0}, "chatter_lines_hz": {"value": [1218.0]},
                                  "cut_force_k_n_per_mm2": {"value": {}}}}}
    base = {"sound": sound, "feed": 900.0, "flutes": 3, "depth": 2.0, "ramp_len": 76.2}
    props = analyses.run("chatter_map", {**base, "wander": []}, ctx)
    assert [p["key"] for p in props] == ["chatter_lines_hz"] and 1218.0 in props[0]["value"]
    K = 800.0
    wander = []
    for i in (1, 2, 3, 5):
        fz = 900.0 / ((10900.0 + 10 * i) * 3)
        wander.append({"slot": i, "offset_mm": K * 2.0 * fz / 52.0, "late_start_mm": 0})
    props = {p["key"]: p for p in analyses.run("chatter_map", {**base, "wander": wander}, ctx)}
    assert props["cut_force_k_n_per_mm2"]["value"]["6061|201"] == pytest.approx(K, rel=1e-3)


# ---- the prior-art Learn tests (sender-failures.md "Learn", proposed-patches-linuxcnc.md P-L1) ----
PRIOR_ART_TESTS = ("xy-squareness", "scale-long", "surface-map", "probe-repeatability", "tool-length-sensor",
                   "spindle-tram", "surfacing-pass", "axis_error_map_x")


def test_prior_art_tests_are_in_the_catalog_with_protocols():
    for tid in PRIOR_ART_TESTS:
        t = catalog.get(tid)
        assert t.setup and t.builder and t.analysis in analyses.ANALYSES, tid
        b = catalog.build(tid)
        assert b["kind"] in ("operator", "refused"), tid
    for tid in ("surface-map", "probe-repeatability", "tool-length-sensor"):  # behind the probe gate
        ids = {s.check.id for s in catalog.get(tid).setup if s.check}
        assert "probe_configured" in ids
        r = catalog.plan_check(tid)
        assert not r["ok"] and "probe" in r["error"].lower()


def test_axis_error_map_recovers_a_known_axis():
    from axiscomp import mapping
    tg = mapping.plan_targets(-290, -10, 11)
    rd = mapping.synthetic(tg, runs=5, pitch_err_um_per_m=300.0, lost_um=120.0, periodic_um=0.0, noise_um=0.3)
    props = {p["key"]: p for p in analyses.run("axis_error_map_x",
                                               {"readings": [[r.target, r.direction, r.actual, r.run] for r in rd]}, {})}
    assert props["pitch_error_x_um_per_m"]["value"] == pytest.approx(300.0, abs=15)
    assert props["lost_motion_x_um"]["value"] == pytest.approx(120.0, abs=2)
    assert props["periodic_error_x_um"]["value"] < 3
    b = catalog.build("axis_error_map_x")
    assert len(b["targets"]) == 11 and len(b["moves"]) == 110


def test_prior_art_analyses():
    sq = analyses.run("xy_squareness", {"x_leg_mm": 300.0, "y_leg_mm": 300.0, "diag_mm": 424.5}, {})[0]
    assert sq["key"] == "squareness_xy_deg" and sq["value"] > 0
    with pytest.raises(analyses.NoData):
        analyses.run("xy_squareness", {"x_leg_mm": 300.0, "y_leg_mm": 300.0, "diag_mm": 700.0}, {})
    sc = analyses.run("scale_long", {"axis": "x", "commanded_mm": 500.0, "measured_mm": 499.5},
                      {"profile": {"params": {"steps_per_mm_x": {"value": 40.0}}}})[0]
    assert sc["value"] == pytest.approx(40.04, abs=1e-3)
    pr = {p["key"]: p["value"] for p in analyses.run(
        "probe_repeatability", {"plate_z": [-50.01, -50.0, -50.02], "stock_z": [-62.7]}, {})}
    assert pr["probe_repeat_um"] == pytest.approx(20.0) and pr["probe_plate_mm"] == pytest.approx(12.69, abs=1e-6)
    with pytest.raises(analyses.NoData, match="sign"):
        analyses.run("tool_length_sensor", {"ref_z": [-40.0, -40.0], "new_z": [-45.0, -45.0], "length_diff_mm": 5.0}, {})
    tr = {p["key"]: p["value"] for p in analyses.run(
        "spindle_tram", {"radius_mm": 50, "x0": 0.0, "x180": 0.05, "y90": 0.0, "y270": -0.02}, {})}
    assert tr == {"spindle_tram_x_mm_per_m": 0.5, "spindle_tram_y_mm_per_m": -0.2}
    assert analyses.run("surfacing_pass", {"heights_mm": [0.0, 0.03, 0.01]}, {})[0]["value"] == pytest.approx(0.03)
    from prior_art import heightmap
    hm = heightmap.from_function(heightmap.plan_grid(-400, -200, -300, -100, 25), lambda x, y: 0.001 * x)
    sm = {p["key"]: p["value"] for p in analyses.run("surface_map", {"map": json.loads(hm.to_json())}, {})}
    assert sm["surface_tilt_mm_per_m"] == pytest.approx(1.0, abs=1e-6) and sm["surface_residual_mm"] < 1e-9


def test_machine_profile_holds_every_key():
    from learn import profile
    import json as _json
    profile.validate_profile(_json.loads((REPO / "machines/shapeoko-4xl/profile.json").read_text()))
