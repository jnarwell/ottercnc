"""Measured machine numbers live in data files, never in code (owner's decision 2026-12-21).

<data root>/machines/<id>/profile.json holds a machine's profile in the shared format, now with a
schema_version so profiles collected as a dataset stay readable: older files are upgraded on load
(upgrade_profile), newer ones are refused rather than misread. The repo ships the owner's Shapeoko
profile as an example machine (CC BY 4.0); code keeps only the per-kind templates (typical values,
confidence "default")."""
from __future__ import annotations

import json

import pytest

from intent import profile as IP
from learn import profile as LP


def _old(root, mid="old"):
    p = LP.create_machine(mid, "Old", "router", "Grbl", root)
    d = {k: v for k, v in p.items() if k != "schema_version"}
    (root / mid / "profile.json").write_text(json.dumps(d))
    return root / mid / "profile.json"


def test_new_profiles_carry_the_schema_version(tmp_path):
    p = LP.create_machine("m1", "M1", "router", "Grbl", tmp_path)
    assert p["schema_version"] == LP.SCHEMA_VERSION == IP.SCHEMA_VERSION
    on_disk = json.loads((tmp_path / "m1" / "profile.json").read_text())
    assert on_disk["schema_version"] == LP.SCHEMA_VERSION


def test_a_profile_without_a_version_is_upgraded_on_load(tmp_path):
    _old(tmp_path)
    assert LP.load_profile("old", tmp_path)["schema_version"] == LP.SCHEMA_VERSION
    assert IP.load("old", tmp_path).to_dict()["schema_version"] == IP.SCHEMA_VERSION


def test_a_newer_profile_is_refused_not_misread(tmp_path):
    f = _old(tmp_path)
    d = json.loads(f.read_text())
    f.write_text(json.dumps({**d, "schema_version": LP.SCHEMA_VERSION + 1}))
    with pytest.raises(LP.ProfileError, match="newer"):
        LP.load_profile("old", tmp_path)
    with pytest.raises(IP.ProfileError, match="newer"):
        IP.load("old", tmp_path)


def test_intent_save_keeps_the_version(tmp_path):
    _old(tmp_path)
    IP.save(IP.load("old", tmp_path), tmp_path)
    assert json.loads((tmp_path / "old" / "profile.json").read_text())["schema_version"] == IP.SCHEMA_VERSION


# ---- the shipped example and a fresh data root --------------------------------------------------
EXAMPLE = LP.EXAMPLES / "shapeoko-4xl" / "profile.json"


def test_the_example_is_a_valid_current_profile_with_measured_values():
    d = json.loads(EXAMPLE.read_text())
    LP.validate_profile(d)
    assert d["schema_version"] == LP.SCHEMA_VERSION
    measured = [k for k, p in d["params"].items() if p["confidence"] == "measured"]
    assert len(measured) >= 10 and all(d["params"][k]["source"] for k in measured)
    assert (LP.EXAMPLES / "LICENSE").read_text().startswith("CC BY 4.0")


def test_a_fresh_data_root_starts_with_the_example(tmp_path):
    root = tmp_path / "machines"
    ids = [m["id"] for m in LP.list_machines(root)]
    assert ids == ["shapeoko-4xl"]
    assert LP.load_profile("shapeoko-4xl", root) == LP.validate_profile(json.loads(EXAMPLE.read_text()))
    assert IP.load("shapeoko-4xl", tmp_path / "other").id == "shapeoko-4xl"  # intent's reader seeds too
    assert LP.read_history("shapeoko-4xl", root)[0]["evidence"]["event"] == "example"


def test_a_root_with_machines_is_left_alone(tmp_path):
    LP.create_machine("mine", "Mine", "router", "Grbl", tmp_path)
    assert [m["id"] for m in LP.list_machines(tmp_path)] == ["mine"]


def test_templates_are_typical_values_only():
    for kind in LP.KINDS:
        assert {p["confidence"] for p in LP.template(kind).values()} == {"default"}


def test_the_seed_is_read_from_the_example_file():
    assert IP.seed_shapeoko_4xl().to_dict() == IP.from_dict(json.loads(EXAMPLE.read_text())).to_dict()


def _distinctive_measured_numbers() -> set[str]:
    """Measured numbers from the example that are not also a template's typical value."""
    d = json.loads(EXAMPLE.read_text())
    typical = {json.dumps(v) for kind in LP.KINDS for v in LP._DEFAULTS[kind].values()}
    out = set()
    for p in d["params"].values():
        if p["confidence"] != "measured":
            continue
        vals = p["value"].values() if isinstance(p["value"], dict) else (
            p["value"] if isinstance(p["value"], list) else [p["value"]])
        for v in vals:
            if isinstance(v, (int, float)) and not isinstance(v, bool) and json.dumps(v) not in typical \
                    and len(repr(v).replace(".", "").rstrip("0")) >= 3:
                out.add(repr(v))
    return out


@pytest.mark.parametrize("rel", ["intent/profile.py", "learn/profile.py", "learn/ingest.py", "studio/mock/learn.json",
                                 "studio/mock/mock.js"])
def test_nothing_measured_is_written_in_code(rel):
    from pathlib import Path
    text = (Path(__file__).parent / rel).read_text()
    found = sorted(n for n in _distinctive_measured_numbers() if n in text)
    assert not found, f"{rel} holds measured values {found}: they belong in a profile file"


def test_any_machine_is_saved_the_same_way(tmp_path):
    """A profile read from another control (a Haas mill here) is stored and read exactly like
    the Shapeoko: same file, same version, sources and dates per value."""
    LP.create_machine("haas-vf2", "Haas VF-2", "mill", "Haas NGC", tmp_path)
    read = {"travel_x_mm": 762.0, "travel_y_mm": 406.0, "travel_z_mm": 508.0, "max_rate_x_mm_min": 25400.0}
    LP.apply_update("haas-vf2", {k: LP.make_param(k, v, confidence="measured", source="Haas NGC settings read 2026-12-21")
                                 for k, v in read.items()}, {"event": "read from the control"}, "agent", tmp_path)
    d = json.loads((tmp_path / "haas-vf2" / "profile.json").read_text())
    assert d["schema_version"] == LP.SCHEMA_VERSION and d["kind"] == "mill"
    assert {k: d["params"][k]["value"] for k in read} == read
    p = IP.load("haas-vf2", tmp_path)
    assert p.value("travel_x_mm") == 762.0 and p.confidence("travel_x_mm") == "measured"
