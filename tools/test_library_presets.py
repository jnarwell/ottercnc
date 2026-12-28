"""Machine presets in studioapi/library/: spec-sheet values only, each with its source; the rest is the
kind's template, untouched."""
import copy
import json

import pytest

from learn import profile as P
from studioapi import profiles as PR

FILES = sorted(PR.LIBRARY.glob("*.json"))


def test_there_are_presets():
    assert len(FILES) >= 6


@pytest.mark.parametrize("f", FILES, ids=lambda f: f.stem)
def test_preset_loads_and_validates(f):
    d = json.loads(f.read_text())
    assert d["format"] == PR.FORMAT and d["version"] == PR.VERSION
    prof = P.validate_profile(copy.deepcopy(d["profile"]))
    assert prof["kind"] in P.KINDS
    assert prof["controller"].strip()
    assert prof["id"] == f.stem
    assert f.stem in {x["key"] for x in PR.library(None) if x["source"] == "shared file"}


@pytest.mark.parametrize("f", FILES, ids=lambda f: f.stem)
def test_preset_values_are_sourced_or_template(f):
    prof = json.loads(f.read_text())["profile"]
    tmpl = P.template(prof["kind"])
    filled = 0
    for k, p in prof["params"].items():
        assert p["confidence"] != "measured", k
        if p["confidence"] == "default":
            assert p == tmpl[k], f"{k}: a default must be the template value exactly"
        else:
            assert p["confidence"] == "estimated", k
            assert "https://" in p["source"], f"{k}: a spec-sheet value names its source URL"
            assert p["sigma"] is None, k
            filled += 1
    assert filled >= 3


@pytest.mark.parametrize("f", FILES, ids=lambda f: f.stem)
def test_controller_source_is_recorded(f):
    d = json.loads(f.read_text())
    assert any(s["field"] == "controller" and s["url"].startswith("https://") for s in d["sources"])


@pytest.mark.parametrize("f", FILES, ids=lambda f: f.stem)
def test_every_preset_has_a_short_name(f):
    """The grid, the machine switcher and the Machines list call a preset by its short name; the
    file keeps its long one for the profile."""
    row = next(x for x in PR.library(None) if x["key"] == f.stem)
    assert row["short"] and "(" not in row["short"] and len(row["short"]) <= 20, row["short"]
    assert row["sub"]
    assert PR.short_for_long()[row["name"]] == row["short"]


def test_a_preset_added_before_short_names_is_shown_by_its_short_name():
    from studioapi import settings as S
    assert S.short_name("Shapeoko 4 XL (Carbide 3D, stock spec)") == "Shapeoko 4 XL"
    assert S.short_name("Sienci LongMill MK2 30x30 (Grbl controller)") == "LongMill MK2"
    assert S.short_name("My garage router") == "My garage router", "a name a person typed stays"


# ---- configurations (studioapi/configure.py): every model's sizes, spindles and add-ons
from studioapi import configure as CF  # noqa: E402

CONFIGURED = [f for f in FILES if CF.axes_of(json.loads(f.read_text()))]


def _combos(d):
    axes = CF.axes_of(d)
    size = next((a for a in axes if a["key"] == "size"), None)
    sp = next((a for a in axes if a["key"] == "spindle"), None)
    for so in (size["options"] if size else [None]):
        ch = {"size": so["value"]} if so else {}
        for s in (CF.options_for(sp, ch) if sp else [None]):
            yield {**ch, **({"spindle": s["value"]} if s else {})}


def test_most_presets_have_configurations():
    assert len(CONFIGURED) >= 6, [f.stem for f in FILES if f not in CONFIGURED]


@pytest.mark.parametrize("f", CONFIGURED, ids=lambda f: f.stem)
def test_every_configuration_resolves_to_a_valid_sourced_profile(f):
    d = json.loads(f.read_text())
    n = 0
    for ch in _combos(d):
        r = CF.resolve(d, ch)
        prof = P.validate_profile(copy.deepcopy(r["file"]["profile"]))
        assert prof["kind"] == d["profile"]["kind"]
        for k, p in r["params"].items():
            assert p["confidence"] in ("estimated", "default"), k
            if p["confidence"] == "estimated":
                assert "https://" in p["source"], (ch, k)
        for fct in r["facts"]:
            assert "https://" in fct["source"], (ch, fct)
        n += 1
    assert n >= (1 if f.stem == "nomad-3" else 2)   # the Nomad 3 comes in one size: only its add-ons are asked


@pytest.mark.parametrize("f", CONFIGURED, ids=lambda f: f.stem)
def test_the_file_is_its_reference_configuration(f):
    """The profile in the file is one of its own sizes (the one its id names), value for value: a
    machine added before configurations reads as that size."""
    d = json.loads(f.read_text())
    size = next(a for a in CF.axes_of(d) if a["key"] == "size")
    ref = [o for o in size["options"] if o.get("id") == d["profile"]["id"]]
    assert len(ref) == 1, "one size carries the file's own id"
    for k, spec in ref[0]["params"].items():
        assert d["profile"]["params"][k]["value"] == spec["value"], k


@pytest.mark.parametrize("f", CONFIGURED, ids=lambda f: f.stem)
def test_sizes_name_the_machine_and_draw_their_bed(f):
    d = json.loads(f.read_text())
    size = next(a for a in CF.axes_of(d) if a["key"] == "size")
    ids = [o["id"] for o in size["options"]]
    assert len(set(ids)) == len(ids)
    for o in size["options"]:
        P.check_id(o["id"])
        assert o["short"] and "(" not in o["short"] and len(o["short"]) <= 20, o["short"]
        assert len(o["footprint_mm"]) == 2 and all(v > 0 for v in o["footprint_mm"])
        assert o["footprint_mm"] == [o["params"]["travel_x_mm"]["value"], o["params"]["travel_y_mm"]["value"]]
    assert d["configure"]["model"] and d["configure"]["sub"]


@pytest.mark.parametrize("f", CONFIGURED, ids=lambda f: f.stem)
def test_a_default_is_only_where_the_maker_has_one_standard(f):
    """Nothing is preselected for a size, and a spindle default names an option that exists."""
    d = json.loads(f.read_text())
    for a in CF.axes_of(d):
        vals = {o["value"] for o in a["options"]}
        if a["key"] == "size":
            assert a.get("default") is None
        dv = a.get("default")
        for v in (dv if isinstance(dv, list) else [dv] if dv is not None else []):
            assert v in vals, (a["key"], v)
        for w in a.get("defaults_when") or []:
            assert w["value"] in vals


@pytest.mark.parametrize("f", CONFIGURED, ids=lambda f: f.stem)
def test_add_ons_only_where_they_change_something(f):
    """An add-on records a probe or tool setter, adds equipment, or changes a limit (a dust boot's Z):
    nothing on the page that the app does not use."""
    d = json.loads(f.read_text())
    for a in CF.axes_of(d):
        if a["key"] != "addons":
            continue
        for o in a["options"]:
            assert o.get("only") or o.get("probe") or o.get("equipment") or o.get("params"), o["value"]
            for e in o.get("equipment") or []:
                from learn import catalog as CAT
                assert e in CAT.EQUIPMENT, e
            if o.get("probe"):
                assert o["probe"] in PB_KINDS


from studioapi import probe as _PB  # noqa: E402
PB_KINDS = set(_PB.KINDS)


def test_the_library_lists_each_model_by_its_model_name():
    rows = {x["key"]: x for x in PR.library(None)}
    assert rows["shapeoko-4-xl"]["model"] == "Shapeoko 4"
    assert rows["haas-vf-2"]["configure"]["axes"][0]["options"][0]["value"] == "vf-1"
    assert all("params" not in o for a in rows["shapeoko-4-xl"]["configure"]["axes"] for o in a["options"])


def test_a_one_size_machine_asks_only_about_its_add_ons():
    """The Nomad 3 has one size and a built-in spindle: setup skips those pages (one option each) and
    offers the BitSetter and BitZero V2 it ships with, both already ticked."""
    d = json.loads((PR.LIBRARY / "nomad-3.json").read_text())
    axes = {a["key"]: a for a in CF.axes_of(d)}
    assert len(axes["size"]["options"]) == 1 and "spindle" not in axes
    assert axes["addons"]["default"] == ["bitsetter", "bitzero"]
    probes = {o["value"]: o.get("probe") for o in axes["addons"]["options"]}
    assert probes == {"bitsetter": "bitsetter", "bitzero": "touch-plate", "none": None}
