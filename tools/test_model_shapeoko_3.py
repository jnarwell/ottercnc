"""The Shapeoko 3 preset (docs/machines/PROCESS.md): it loads, its sizes and Z options give Carbide's own
travel table, its Grbl settings are the public owner dumps it cites, every error term carries a source and
a kind, the 3D model it names exists, and the dialect behaves in the Grbl simulator and the core bench.
docs/machines/shapeoko-3/SOURCES.md gives every number's source."""
import copy
import json
import time
from pathlib import Path

import pytest

from controllers.firmsim import FirmwareSim, config_for
from controllers.planner import AxisLimits
from learn import profile as P
from simmachine import spec as SPEC
from studioapi import configure as CFG
from studioapi import profiles as PR

TOOLS = Path(__file__).resolve().parent
PRESET = PR.LIBRARY / "shapeoko-3.json"
KINDS = {"vendor", "paper", "measured_public", "typical", "measured"}

# Carbide's travel table (William Adams, Carbide 3D, community topic 27681 post 11): X, Y, Z
TABLE = {("shapeoko-3", None): (420, 430, 95), ("shapeoko-3", "belt-z"): (420, 430, 100),
         ("shapeoko-3", "hdz"): (420, 430, 140), ("shapeoko-3-xl", None): (830, 430, 95),
         ("shapeoko-3-xl", "belt-z"): (830, 430, 100), ("shapeoko-3-xl", "hdz"): (830, 430, 140),
         ("shapeoko-3-xxl", None): (830, 850, 95), ("shapeoko-3-xxl", "belt-z"): (830, 850, 100),
         ("shapeoko-3-xxl", "hdz"): (830, 850, 140)}
# the owner dumps' Z-specific settings ($3, $102, $112, $122, $132); every other setting is the same
DUMPS = {None: {"$3": 2, "$102": 200.0, "$112": 1000.0, "$122": 270.0, "$132": 95.0},     # MattCA 2021-01-11
         "belt-z": {"$3": 6, "$102": 40.0, "$112": 5000.0, "$122": 400.0, "$132": 100.0},  # bhamm 2020, Coachlos 2023
         "hdz": {"$3": 2, "$102": 320.0, "$112": 1300.0, "$122": 100.0, "$132": 150.0}}    # gdon_2003 2021-01-23
COMMON = {"$0": 10, "$1": 255, "$2": 0, "$4": 0, "$5": 0, "$6": 0, "$10": 255, "$11": 0.02, "$12": 0.01, "$13": 0,
          "$20": 0, "$21": 0, "$22": 1, "$23": 0, "$24": 100.0, "$25": 2000.0, "$26": 25, "$27": 3.0, "$30": 1000,
          "$31": 0, "$32": 0, "$100": 40.0, "$101": 40.0, "$110": 10000.0, "$111": 10000.0, "$120": 500.0,
          "$121": 500.0, "$130": 845.0, "$131": 850.0}


def doc() -> dict:
    return json.loads(PRESET.read_text())


def sim() -> dict:
    return doc()["sim"]


def block(option: str | None) -> dict:
    """The sim block with one sim.options entry fitted (the core's shallow update)."""
    s = sim()
    if option:
        s.update(copy.deepcopy(s["options"][option]))
    return s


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


def sim_config(b: dict, **kw):
    c, st = b["controller"], b["controller"]["settings"]
    axes = tuple(AxisLimits(st[f"${100 + i}"], st[f"${110 + i}"], st[f"${120 + i}"]) for i in range(3))
    base = dict(axes=axes, junction_deviation_mm=st["$11"],
                planner_blocks=c.get("planner_blocks_reported") or c["planner_blocks"],
                rx_bytes=c["rx_buffer"], soft_limits=bool(st["$20"]), homing_enabled=bool(st["$22"]),
                report_wpos=not (int(st["$10"]) & 1))
    return config_for(c["family"], **{**base, **kw})


# ---------------------------------------------------------------- the preset
def test_preset_loads_validates_and_is_in_the_library_with_its_short_name():
    d = doc()
    P.validate_profile(copy.deepcopy(d["profile"]))
    assert d["profile"]["id"] == "shapeoko-3" and d["profile"]["kind"] == "router"
    assert "shapeoko-3" in {x["key"] for x in PR.library(None) if x["source"] == "shared file"}
    assert PR.SHORT_NAMES["shapeoko-3"] == ("Shapeoko 3", "Carbide 3D")


def test_sizes_are_configure_options_with_their_own_ids():
    axes = {a["key"]: a for a in doc()["configure"]["axes"]}
    assert set(axes) == {"size", "spindle", "addons"}
    sizes = axes["size"]["options"]
    assert [o["id"] for o in sizes] == ["shapeoko-3", "shapeoko-3-xl", "shapeoko-3-xxl"]
    for o in sizes:
        for k, p in o["params"].items():
            assert "https://" in p["source"], (o["id"], k)
    pub = CFG.public(doc())
    assert pub and [o["value"] for o in pub["axes"][0]["options"]] == ["standard", "xl", "xxl"]
    for sid, (x, y, z) in (("xl", (830, 430, 95)), ("xxl", (830, 850, 95))):
        prof = CFG.resolve(doc(), {"size": sid, "spindle": "ccr", "addons": ["none"]})
        params = prof.get("params", prof)
        assert params["travel_x_mm"]["value"] == x and params["travel_y_mm"]["value"] == y


@pytest.mark.parametrize("mid,option", sorted(TABLE, key=str))
def test_travel_is_carbides_table_for_every_size_and_z(mid, option):
    s = SPEC.spec_for(mid, [option] if option else [])
    assert (s.travel["X"], s.travel["Y"], s.travel["Z"]) == TABLE[(mid, option)]


@pytest.mark.parametrize("option", [None, "belt-z", "hdz"])
def test_settings_are_the_owner_dumps_and_each_option_carries_a_whole_controller(option):
    """sim.options merge with a shallow update, so a Z option must carry every setting, not only its Z ones."""
    st = block(option)["controller"]["settings"]
    assert st == {**COMMON, **DUMPS[option]}
    s = SPEC.spec_for("shapeoko-3", [option] if option else [])
    z = s.axes["Z"]
    assert (z["steps_per_mm"], z["max_rate_mm_min"], z["accel_mm_s2"]) == (DUMPS[option]["$102"], DUMPS[option]["$112"], DUMPS[option]["$122"])
    assert s.axes["X"] == {"steps_per_mm": 40.0, "max_rate_mm_min": 10000.0, "accel_mm_s2": 500.0}


def test_drive_by_z_option():
    assert block(None)["drive"]["Z"] == "lead_screw"
    assert block("belt-z")["drive"]["Z"] == "belt"
    assert block("hdz")["drive"]["Z"] == "ball_screw"
    for o in (None, "belt-z", "hdz"):
        d = block(o)["drive"]
        assert d["X"] == d["Y"] == "belt" and d["motors"] == "stepper_open"


def test_sim_block_shape():
    s = sim()
    assert s["version"] == 1 and s["model3d"] == "shapeoko-3"
    c = s["controller"]
    assert (c["family"], c["version"], c["opt"], c["rx_buffer"]) == ("grbl11", "1.1f.20170131", "VNPR", 128)
    assert c["planner_blocks"] == 15 and c["planner_blocks_reported"] == 14 and c["travel_from_params"] is True
    assert s["spindle"]["kind"] == "router" and s["tool_changer"] is None and s["rotary"] is None
    assert s["bed"]["size_mm"] == [717.55, 580.0]
    assert isinstance(s["missing"], list) and s["missing"]


def test_every_error_term_has_value_unit_source_and_kind():
    found = dict(sim()["errors"])
    for o in doc()["configure"]["axes"][0]["options"]:
        found.update((o.get("sim") or {}).get("errors") or {})
    assert found, "the XXL carries one public measured term"
    for k, e in found.items():
        assert set(e) >= {"value", "unit", "source", "kind"}, k
        assert e["kind"] in KINDS and e["value"] is not None and len(e["source"]) > 20, k
        if e["kind"] == "measured_public":
            assert "https://" in e["source"], k


def test_sources_are_public_and_none_is_carbide_motion():
    """Carbide's EULA forbids reverse engineering; nothing in the preset may come from the program."""
    blob = PRESET.read_text().lower()
    for word in ("disassembl", "decompil", "getconfig", "gettravel", "otool", "objdump"):
        assert word not in blob, word


def test_the_3d_model_named_exists_with_that_id():
    js = (TOOLS / "twin" / "js" / "models" / "shapeoko-3.js").read_text()
    assert "export const id = 'shapeoko-3'" in js
    assert "export function dims(" in js and "export function build(" in js


# ---------------------------------------------------------------- the dialect in the simulator
def test_boots_in_alarm_because_homing_is_on():
    s = FirmwareSim(sim_config(sim()), clock=Clock())
    out = drain(s)
    assert out[0].startswith("Grbl 1.1f")
    assert any("'$H'|'$X' to unlock" in x for x in out)


def test_core_bench_reports_the_boards_build_info():
    from simmachine import build
    g = build.bench_for("shapeoko-3").grbl
    g.write(b"$I\n")
    out, t0 = [], time.monotonic()
    while "ok" not in out and time.monotonic() - t0 < 2.0:
        if (b := g.readline()):
            out.append(b.decode().strip())
    assert "[VER:1.1f.20170131:]" in out and "[OPT:VNPR,14,128]" in out


def test_planner_holds_fourteen_blocks_then_lines_wait_in_rx():
    c = Clock()
    s = FirmwareSim(sim_config(sim(), homing_enabled=False), clock=c)
    drain(s)
    s.write(b"G91\n")
    drain(s)
    for _ in range(20):
        s.write(b"G1 X-1 F100\n")
    assert drain(s).count("ok") == 14
    assert s.rx.count(b"\n") == 6


def test_belt_z_axis_limits_in_the_simulator():
    cfg = sim_config(block("belt-z"))
    assert [(a.steps_per_mm, a.max_rate_mm_min, a.accel_mm_s2) for a in cfg.axes] == [
        (40.0, 10000.0, 500.0), (40.0, 10000.0, 500.0), (40.0, 5000.0, 400.0)]
