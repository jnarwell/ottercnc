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
