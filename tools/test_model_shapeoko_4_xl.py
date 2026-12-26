"""The Shapeoko 4 XL preset's sim block (docs/machines/PROCESS.md): it loads, every value carries a
source and a kind, the measured terms agree with the fitted model and the owner's profile they cite,
the 3D model it names exists, and the controller dialect it describes behaves in the Grbl simulator."""
import copy
import json
import re
from pathlib import Path

import pytest

from controllers.firmsim import FirmwareSim, config_for
from controllers.planner import AxisLimits
from learn import profile as P
from studioapi import profiles as PR

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
PRESET = PR.LIBRARY / "shapeoko-4-xl.json"
FITTED = TOOLS / "models" / "shapeoko4xl.json"
PROFILE = REPO / "machines" / "shapeoko-4xl" / "profile.json"
KINDS = {"vendor", "paper", "measured_public", "typical", "measured"}  # measured: the owner's own runs


def doc() -> dict:
    return json.loads(PRESET.read_text())


def sim() -> dict:
    return doc()["sim"]


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def drain(s) -> list[str]:
    out = []
    while (b := s.readline()):
        out.append(b.decode().strip())
    return out


def sim_config(block: dict, **kw):
    """The Grbl simulator's config from the preset's controller block (dialect as data)."""
    c, st = block["controller"], block["controller"]["settings"]
    axes = tuple(AxisLimits(st[f"${100 + i}"], st[f"${110 + i}"], st[f"${120 + i}"]) for i in range(3))
    base = dict(axes=axes, junction_deviation_mm=st["$11"], planner_blocks=c["planner_blocks"],
                rx_bytes=c["rx_buffer"], soft_limits=bool(st["$20"]), homing_enabled=bool(st["$22"]),
                report_wpos=not (int(st["$10"]) & 1))
    return config_for(c["family"], **{**base, **kw})


# ---------------------------------------------------------------- the preset
def test_preset_still_loads_and_keeps_its_profile():
    d = doc()
    P.validate_profile(copy.deepcopy(d["profile"]))
    assert d["profile"]["id"] == "shapeoko-4-xl"
    assert "shapeoko-4-xl" in {x["key"] for x in PR.library(None) if x["source"] == "shared file"}


def test_sim_block_shape():
    s = sim()
    assert s["version"] == 1 and s["model3d"] == "shapeoko-4-xl"
    assert s["drive"]["X"] == s["drive"]["Y"] == "belt" and s["drive"]["Z"] == "lead_screw"
    assert s["drive"]["motors"] == "stepper_open"
    assert s["controller"]["family"] == "grbl11"
    assert s["spindle"]["kind"] == "router" and s["tool_changer"] is None and s["rotary"] is None
    assert s["bed"]["kind"] == "slats" and s["bed"]["size_mm"] == [992.0, 600.0]
    for k in ("drive", "controller", "spindle", "bed"):
        blob = json.dumps(s[k])
        assert "source" in s[k] or "notes" in s[k], k
        assert blob.strip()


def test_every_error_term_has_value_unit_source_and_kind():
    errs = sim()["errors"]
    assert errs
    for k, e in errs.items():
        assert set(e) >= {"value", "unit", "source", "kind"}, k
        assert e["kind"] in KINDS, k
        assert e["value"] is not None and len(e["source"]) > 20, k
        if e["kind"] == "measured":
            assert "tools/models/shapeoko4xl.json" in e["source"] or "machines/shapeoko-4xl/profile.json" in e["source"], k
        if e["kind"] == "measured_public":
            assert "https://" in e["source"], k


def test_measured_terms_match_the_fitted_model_they_cite():
    errs, fit = sim()["errors"], json.loads(FITTED.read_text())
    ax = {a["name"]: a for a in fit["axes"]}
    for k, e in errs.items():
        m = re.fullmatch(r"([XYZ])\.(loop\.)?(\w+)", k)
        if not m or "tools/models/shapeoko4xl.json" not in e["source"]:
            continue
        a = ax[m.group(1)]
        want = a["loop"][m.group(3)] if m.group(2) else a[m.group(3)]
        assert e["value"] == pytest.approx(want, abs=5e-3) if not isinstance(want, list) else e["value"] == want, k
    assert errs["lost_motion_x_um"]["value"] == pytest.approx(ax["X"]["lost_motion_um"])
    assert errs["lost_motion_y_um"]["value"] == pytest.approx(ax["Y"]["lost_motion_um"])
    assert errs["stiffness_y_n_per_mm"]["value"] == pytest.approx(ax["Y"]["loop"]["stiffness_N_per_mm"])


def test_profile_terms_match_the_owner_profile():
    errs, prof = sim()["errors"], json.loads(PROFILE.read_text())["params"]
    assert errs["stiffness_x_n_per_mm"]["value"] == prof["stiffness_x_n_per_mm"]["value"]
    assert errs["chatter_lines_hz"]["value"] == prof["chatter_lines_hz"]["value"]
    dial = sim()["spindle"]["dial"]
    assert {k: float(v) for k, v in dial.items()} == prof["spindle_dial_rpm"]["value"]


def test_controller_settings_match_the_fitted_models_dump():
    st, fit = sim()["controller"]["settings"], json.loads(FITTED.read_text())
    for i, a in enumerate(fit["axes"]):
        assert st[f"${100 + i}"] == a["steps_per_mm"]
        assert st[f"${110 + i}"] == a["max_rate_mm_min"]
        assert st[f"${120 + i}"] == a["accel_mm_s2"]
    assert st["$11"] == fit["junction_deviation_mm"]


def test_the_3d_model_named_exists_with_that_id():
    js = (TOOLS / "twin" / "js" / "models" / "shapeoko-4-xl.js").read_text()
    assert "export const id = 'shapeoko-4-xl'" in js
    assert "export function dims(" in js and "export function build(" in js


# ---------------------------------------------------------------- the dialect in the simulator
def test_boots_in_alarm_because_homing_is_on():
    s = FirmwareSim(sim_config(sim()), clock=Clock())
    out = drain(s)
    assert out[0].startswith("Grbl 1.1f")
    assert any("'$H'|'$X' to unlock" in x for x in out)


def test_build_info_reports_planner_and_rx_buffer():
    s = FirmwareSim(sim_config(sim()), clock=Clock())
    drain(s)
    s.write(b"$I\n")
    out = drain(s)
    assert "[VER:1.1f.20170131:]" in out
    opt = next(x for x in out if x.startswith("[OPT:"))
    assert opt.endswith(",14,128]")


def test_build_info_option_letters_match_the_board():
    """The core simulator (gserve --sim shapeoko-4-xl) reads sim.controller.opt: [OPT:VNPR,14,128], as the
    board says (2026-12-13 transcript). Plain firmsim knows nothing of the block and says VNZ."""
    import time

    from simmachine import build
    g = build.bench_for("shapeoko-4-xl").grbl
    g.write(b"$I\n")
    out, t0 = [], time.monotonic()
    while "ok" not in out and time.monotonic() - t0 < 2.0:
        if (b := g.readline()):
            out.append(b.decode().strip())
    assert "[VER:1.1f.20170131:]" in out and "[OPT:VNPR,14,128]" in out


def test_soft_limits_off_lets_a_homed_move_leave_the_travel():
    c = Clock()
    s = FirmwareSim(sim_config(sim()), clock=c)
    drain(s)
    s.write(b"$H\n")
    c.t = 1.0
    drain(s)
    s.write(b"G53 G0 X-2000\n")  # $20=0: no soft-limit alarm, as on this machine
    out = drain(s)
    assert "ok" in out and not any(x.startswith("ALARM") for x in out)


def test_planner_holds_fourteen_blocks_then_lines_wait_in_rx():
    c = Clock()
    s = FirmwareSim(sim_config(sim(), homing_enabled=False), clock=c)
    drain(s)
    s.write(b"G91\n")
    drain(s)
    for _ in range(20):  # one line at a time, well inside the 128-byte RX buffer
        s.write(b"G1 X-1 F100\n")
    assert drain(s).count("ok") == 14
    assert s.rx.count(b"\n") == 6  # the rest wait in RX until the planner has room


def test_axis_limits_come_from_the_dollar_settings():
    cfg = sim_config(sim())
    assert [(a.steps_per_mm, a.max_rate_mm_min, a.accel_mm_s2) for a in cfg.axes] == [
        (40.0, 10000.0, 500.0), (40.0, 10000.0, 500.0), (200.0, 1000.0, 270.0)]
    assert cfg.junction_deviation_mm == 0.02 and cfg.report_wpos is False
