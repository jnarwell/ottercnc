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
