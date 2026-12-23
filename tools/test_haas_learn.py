"""Learning a Haas: VF templates (typical, cited), learn on connect against the simulator, and
passive spindle-load learning recovering the simulator's hidden cutting-force coefficient."""
from __future__ import annotations
import datetime as dt

import json

import pytest

from controllers import haas as H
from controllers.haas_model import HaasMachine
from controllers.haas_sim import HaasSim, demo_program
from learn import analyses, catalog
from learn import haas_learn as HL
from learn import haas_passive as HPV
from learn import profile as P


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def sim():
    s = HaasSim(HaasMachine(clock=Clock()), mtc_port=0, mdc_port=0)
    yield s
    s.close()


def _reader(s):
    return H.HaasReader("127.0.0.1", s.mtc_port, s.mdc_port, timeout=1.0, gap_s=0)


def test_vf_template_is_typical_and_cited():
    t = HL.vf_template("VF2D")
    assert t["travel_x_mm"]["value"] == 762.0 and t["spindle_max_rpm"]["value"] == 8100.0
    assert all(p["confidence"] == "default" for p in t.values())
    assert all("Haas VF-series spec sheet" in p["source"] and "VF-2" in p["source"] for p in t.values())
    assert "not in the table" in HL.vf_template("UMC-750")["travel_x_mm"]["source"]
    assert HL.model_key("VF-4SS") == "VF-4" and HL.model_key("ST-10") is None


def test_learn_on_connect(sim, tmp_path):
    r = _reader(sim)
    ident = r.identity()
    prof = HL.create_haas_machine("vf2", "VF-2", ident["model"], ident["software"], tmp_path,
                                  generation=ident["generation"])
    assert prof["kind"] == "mill" and prof["controller"].startswith("Haas NGC 100.24")
    got = HL.learn_on_connect("vf2", r, tmp_path)
    read = got["read"]
    assert read["source"] == "read from the control" and read["read_at"]
    assert read["identity"]["serial"] == "1234567" and read["units"] == "inch"
    assert read["tool_table"]["1"]["diameter_mm"] == pytest.approx(12.7)
    assert read["work_offsets"]["G54"][:2] == pytest.approx([-381.0, -203.0])
    p = P.load_profile("vf2", tmp_path)["params"]
    assert p["travel_y_mm"]["value"] == 406.0 and p["travel_y_mm"]["source"].startswith("read from the control")
    assert p["spindle_max_rpm"]["confidence"] == "measured"
    # nothing claimed that was not read: typical VMC values stay "default", each naming its source
    for k in ("stiffness_x_n_per_mm", "lost_motion_x_um", "steps_per_mm_x"):
        assert p[k]["confidence"] == "default" and p[k]["source"] not in ("template", "") and "not this machine" in p[k]["source"] or "Setting 9" in p[k]["source"]
    assert p["stiffness_x_n_per_mm"]["value"] >= 10000  # a VMC, not the router template's 2000 N/mm
    assert p["steps_per_mm_x"]["value"] == 1000.0 and p["runner_feed_cap_xy_mm_min"]["value"] == 16510.0
    assert p["spindle_dial_rpm"]["value"] == {}  # a programmable spindle has no dial table
    on_disk = json.loads((tmp_path / "vf2" / "control.json").read_text())
    assert on_disk["read_at"] == read["read_at"]
    hist = P.read_history("vf2", tmp_path)
    assert any(h["evidence"].get("event") == "learned on connect" for h in hist)
    props = analyses.run("haas_control", {"read": read}, {"date": "2026-12-21"})
    assert {x["key"] for x in props} == {"travel_x_mm", "travel_y_mm", "travel_z_mm", "spindle_max_rpm"}


def test_catalog_haas_gets_only_its_read_tests():
    ids = {t.id for t in catalog.for_kind("mill", "Haas NGC 100.24")}
    assert ids == {"haas-control", "haas-passive-load"}
    assert "haas-control" not in {t.id for t in catalog.for_kind("mill", "")}
    assert "haas-control" not in {t.id for t in catalog.for_kind("mill", "linuxcnc 2.9")}
    assert not catalog.lint() if hasattr(catalog, "lint") else True


def _run_passive(sim, tmp_path, n=500, dt=0.25):
    r = _reader(sim)
    HL.create_haas_machine("vf2", "VF-2", "VF2D", "x", tmp_path)
    read = HL.learn_on_connect("vf2", r, tmp_path)["read"]
    text, cuts = demo_program()
    HPV.save_cut_map("vf2", 1234, cuts, "G54", tmp_path)
    lp = HPV.PassiveLearner("vf2", tmp_path, rated_power_w=sim.machine.spec.rated_power_w, control=read)
    for _ in range(n):
        sim.machine.clock.t += dt
        lp.feed(r.snapshot())
    return lp


def test_passive_learning_recovers_the_hidden_kc(sim, tmp_path):
    lp = _run_passive(sim, tmp_path)
    fit = lp.save()
    f = fit["6061|T1"]
    assert f["confidence"] in ("medium", "high") and f["n"] >= 15
    assert f["kc_n_mm2"] == pytest.approx(750.0, rel=0.12)  # the simulator's truth for 6061
    p = P.load_profile("vf2", tmp_path)["params"]["cut_force_k_n_per_mm2"]
    assert p["confidence"] == "estimated" and p["value"]["6061|T1"] == f["kc_n_mm2"]
    assert "spindle load" in p["source"]
    lp2 = HPV.PassiveLearner("vf2", tmp_path, rated_power_w=22400.0, control=lp.control)
    assert lp2.fit()["6061|T1"]["n"] == f["n"]  # survives a restart
    assert analyses.run("haas_passive", {"fit": fit}, {"date": "2026-12-21"})[0]["confidence"] == "estimated"


def test_passive_never_overrules_a_measured_value(sim, tmp_path):
    lp = _run_passive(sim, tmp_path, n=300)
    meas = P.make_param("cut_force_k_n_per_mm2", {"6061|201": 820.0}, confidence="measured", source="chatter-map")
    P.apply_update("vf2", {"cut_force_k_n_per_mm2": meas}, {"event": "test"}, "t", tmp_path)
    lp.save()
    assert P.load_profile("vf2", tmp_path)["params"]["cut_force_k_n_per_mm2"]["value"] == {"6061|201": 820.0}


def test_light_cuts_stay_low_confidence():
    lp = HPV.PassiveLearner.__new__(HPV.PassiveLearner)
    lp.samples = {"6061|x": [700.0] * 60}
    lp.signal = {"6061|x": [0.3] * 60}
    assert lp.fit()["6061|x"]["confidence"] == "low"


def test_program_numbers():
    assert HPV.program_number("O01234 SIM SIDE CUTS") == "O01234"
    assert HPV.program_number("1234.nc") == "O01234"
    assert HPV.program_number("M4036-985-S4036-985-1-Top.nc") is None


def test_passive_does_not_rewrite_the_profile_for_noise(sim, tmp_path):
    """Every profile write makes plans solved before it unwritable ("solve again"): a fit that
    moves less than two standard errors leaves the profile alone."""
    lp = _run_passive(sim, tmp_path)
    fit = lp.save()
    n0 = len(P.read_history("vf2", tmp_path))
    f = fit["6061|T1"]
    lp.fit = lambda: {"6061|T1": {**f, "kc_n_mm2": f["kc_n_mm2"] + f["sigma_n_mm2"]}}  # within the noise
    lp.save()
    assert len(P.read_history("vf2", tmp_path)) == n0
    lp.fit = lambda: {"6061|T1": {**f, "kc_n_mm2": f["kc_n_mm2"] + 3 * f["sigma_n_mm2"]}}  # a real change
    later = dt.datetime.now() + HPV.SNAPSHOT_GAP + dt.timedelta(minutes=1)
    lp.save(now=later)
    assert len(P.read_history("vf2", tmp_path)) == n0 + 1


def test_passive_takes_one_snapshot_a_day_at_most(sim, tmp_path):
    """The profile is a periodic snapshot of the machinist's own cuts, not a live calibration:
    a real change the same day waits for the next day, and every snapshot is a history line."""
    lp = _run_passive(sim, tmp_path)
    t0 = dt.datetime(2026, 12, 22, 9, 0)
    fit = lp.save(now=t0)
    n0 = len(P.read_history("vf2", tmp_path))
    f = fit["6061|T1"]
    lp.fit = lambda: {"6061|T1": {**f, "kc_n_mm2": f["kc_n_mm2"] + 5 * f["sigma_n_mm2"]}}
    lp.save(now=t0 + dt.timedelta(hours=6))
    assert len(P.read_history("vf2", tmp_path)) == n0            # same day: waits
    lp.save(now=t0 + dt.timedelta(hours=25))
    assert len(P.read_history("vf2", tmp_path)) == n0 + 1        # next day: one snapshot
    again = HPV.PassiveLearner.__new__(HPV.PassiveLearner)        # the gap survives a restart
    again.__dict__.update(lp.__dict__); again.snapshot_at = None; again._restore()
    assert again.snapshot_at == (t0 + dt.timedelta(hours=25)).isoformat(timespec="seconds")


def test_reconnect_with_nothing_changed_adds_no_history(sim, tmp_path):
    """hunt2 haas m7: four 'confirmed' rows per read, twelve after three reads."""
    r = _reader(sim)
    ident = r.identity()
    HL.create_haas_machine("vf2", "VF-2", ident["model"], ident["software"], tmp_path, generation=ident["generation"])
    HL.learn_on_connect("vf2", r, tmp_path)
    n = len(P.read_history("vf2", tmp_path))
    HL.learn_on_connect("vf2", r, tmp_path)
    HL.learn_on_connect("vf2", r, tmp_path)
    assert len(P.read_history("vf2", tmp_path)) == n


# ---------------------------------------------------------------- library Haas added before the VMC values
def _old_library_haas(root, mid="haas-vf-2"):
    """A Haas VF-2 as the library added it before f84ceb1: the preset file as is, template stiffness."""
    from pathlib import Path
    prof = json.loads((Path(HL.PRESETS) / "haas-vf-2.json").read_text())["profile"]
    prof["id"] = mid
    (root / mid).mkdir(parents=True)
    (root / mid / "profile.json").write_text(json.dumps(prof))
    return prof


def test_an_old_library_haas_gets_the_vmc_values_on_load(tmp_path):
    from intent import profile as IP
    old = _old_library_haas(tmp_path)
    assert old["params"]["stiffness_x_n_per_mm"]["value"] == 2000.0
    prof = P.load_profile("haas-vf-2", tmp_path)
    for k, (v, src) in HL.VMC_TYPICAL.items():
        assert prof["params"][k]["value"] == v and prof["params"][k]["source"] == src, k
    keys = {r["key"] for r in P.read_history("haas-vf-2", tmp_path) if (r.get("evidence") or {}).get("event") == "servo-VMC typical values"}
    assert set(HL.VMC_TYPICAL) <= keys
    # spec-sheet values from the preset are left as they were
    assert prof["params"]["travel_x_mm"] == old["params"]["travel_x_mm"]
    # the second load changes nothing, and the planner's loader reads the same machine
    n = len(P.read_history("haas-vf-2", tmp_path))
    assert HL.migrate_template("haas-vf-2", tmp_path) == [] and len(P.read_history("haas-vf-2", tmp_path)) == n
    assert IP.load("haas-vf-2", tmp_path).to_dict()["params"]["stiffness_y_n_per_mm"]["value"] == 18400.0


def test_a_measured_value_on_an_old_library_haas_is_never_overwritten(tmp_path):
    from intent import profile as IP
    prof = _old_library_haas(tmp_path)
    mine = P.make_param("stiffness_x_n_per_mm", 9100.0, confidence="measured", sigma=400.0,
                        source="tap test 2026-12-20 (Learn)", date="2026-12-20")
    learned = P.make_param("lost_motion_y_um", 11.0, confidence="estimated", source="Learn: reversal test", date="2026-12-20")
    prof["params"]["stiffness_x_n_per_mm"], prof["params"]["lost_motion_y_um"] = mine, learned
    (tmp_path / "haas-vf-2" / "profile.json").write_text(json.dumps(prof))
    # loaded first by the planner this time
    got = IP.load("haas-vf-2", tmp_path).to_dict()["params"]
    assert got["stiffness_x_n_per_mm"]["value"] == 9100.0 and got["stiffness_x_n_per_mm"]["confidence"] == "measured"
    assert got["lost_motion_y_um"]["value"] == 11.0
    assert got["stiffness_y_n_per_mm"]["value"] == 18400.0 and got["lost_motion_x_um"]["value"] == 2.2  # still template: migrated


def test_a_router_or_a_non_vf_mill_is_not_migrated(tmp_path):
    prof = _old_library_haas(tmp_path, "my-mill")
    prof["controller"], prof["name"] = "LinuxCNC 2.9", "Bridgeport"
    (tmp_path / "my-mill" / "profile.json").write_text(json.dumps(prof))
    assert HL.migrate_template("my-mill", tmp_path) == []
    assert P.load_profile("my-mill", tmp_path)["params"]["stiffness_x_n_per_mm"]["value"] == 2000.0
