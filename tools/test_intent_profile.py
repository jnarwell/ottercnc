"""Machine profile: schema, round trip, seeded values (intent/profile.py).

    uv run pytest -q -p no:cacheprovider test_intent_profile.py
"""
from __future__ import annotations

import json

import pytest

from intent import profile as P


def test_seed_round_trip(tmp_path):
    seed = P.seed_shapeoko_4xl()
    path = P.save(seed, tmp_path)
    assert path == tmp_path / "shapeoko-4xl" / "profile.json"
    back = P.load("shapeoko-4xl", tmp_path)
    assert back.to_dict() == seed.to_dict()
    assert json.loads(path.read_text()) == seed.to_dict()


def test_committed_profile_loads_with_every_required_key():
    """machines/shapeoko-4xl/profile.json is written by learn.ingest (one store); intent reads it."""
    d = P.load("shapeoko-4xl").to_dict()
    assert set(P.REQUIRED) <= set(d["params"])


def test_schema_exact_fields_and_required_keys():
    d = P.seed_shapeoko_4xl().to_dict()
    assert set(d) == {"schema_version", "id", "name", "kind", "controller", "params"}  # versioned 2026-12-21
    for k, p in d["params"].items():
        assert set(p) == set(P.FIELDS), k
        assert p["confidence"] in P.CONFIDENCE
    for k in P.REQUIRED:
        assert k in d["params"]
    assert P.validate(d) == []


def test_seeded_measured_values():
    """The example's numbers come from its file (measured values are data, not code)."""
    import json

    from learn import profile as LP
    d = json.loads((LP.EXAMPLES / "shapeoko-4xl" / "profile.json").read_text())["params"]
    p = P.seed_shapeoko_4xl()
    for key in ("spindle_dial_rpm", "lost_motion_x_um", "stiffness_x_n_per_mm", "stiffness_y_n_per_mm"):
        assert p.value(key) == d[key]["value"] and p.confidence(key) == "measured"
    k = p.param("cut_force_k_n_per_mm2")
    assert "6061|201" in k["value"] and k["confidence"] == "estimated" and k["source"]


def test_with_param_is_immutable():
    p = P.seed_shapeoko_4xl()
    q = p.with_param("stiffness_x_n_per_mm", 60.0, "N/mm", "measured", 2.0, "learn:stiffness-gauge-x", "2026-12-21")
    before = p.value("stiffness_x_n_per_mm")
    assert before != 60.0 and q.value("stiffness_x_n_per_mm") == 60.0
    assert p.value("stiffness_x_n_per_mm") == before
    with pytest.raises(TypeError):
        p.params["stiffness_x_n_per_mm"] = {}  # read-only mapping


@pytest.mark.parametrize("mutate, msg", [
    (lambda d: d["params"]["accel_x_mm_s2"].update(confidence="guess"), "confidence"),
    (lambda d: d["params"]["accel_x_mm_s2"].update(date="19 Dec"), "date"),
    (lambda d: d["params"]["accel_x_mm_s2"].pop("sigma"), "missing sigma"),
    (lambda d: d["params"]["accel_x_mm_s2"].update(note="x"), "unknown field"),
    (lambda d: d["params"].pop("travel_z_mm"), "missing param travel_z_mm"),
    (lambda d: d.update(kind="laser"), "kind"),
])
def test_validation_rejects(mutate, msg):
    d = P.seed_shapeoko_4xl().to_dict()
    mutate(d)
    errs = P.validate(d)
    assert any(msg in e for e in errs), errs
    with pytest.raises(P.ProfileError):
        P.from_dict(d)


def test_bad_machine_id_refused(tmp_path):
    with pytest.raises(P.ProfileError):
        P.load("../etc", tmp_path)


def test_learn_test_names():
    assert P.learn_test("cut_force_k_n_per_mm2", "201") == "learn:chatter-map:201"
    assert P.learn_test("nonexistent") == "learn:review"
