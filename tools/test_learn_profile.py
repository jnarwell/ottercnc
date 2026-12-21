import copy
import json

import pytest

from learn import profile as P


@pytest.mark.parametrize("kind", P.KINDS)
def test_templates_are_valid_and_complete(kind, tmp_path):
    p = P.create_machine(f"m-{kind}", f"A {kind}", kind, "grbl", tmp_path)
    assert set(p["params"]) == set(P.KEYS)
    assert all(v["confidence"] == "default" for v in p["params"].values())


def test_schema_round_trip_is_exact(tmp_path):
    p = P.create_machine("rt", "Round trip", "router", "Grbl 1.1f", tmp_path)
    raw = json.loads((tmp_path / "rt" / "profile.json").read_text())
    assert list(raw) == list(P.TOP_FIELDS)
    for v in raw["params"].values():
        assert sorted(v) == sorted(P.PARAM_FIELDS)
    assert P.load_profile("rt", tmp_path) == p
    new = P.apply_update("rt", {"cut_force_k_n_per_mm2": P.make_param(
        "cut_force_k_n_per_mm2", {"6061|201": 812.0}, confidence="measured", source="chatter-map", sigma=40.0,
        date="2026-12-20")}, {"test": "x"}, "t", tmp_path)
    assert P.load_profile("rt", tmp_path) == new
    assert new["params"]["cut_force_k_n_per_mm2"]["value"] == {"6061|201": 812.0}


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(extra=1),
    lambda p: p.update(kind="laser"),
    lambda p: p["params"].pop("lost_motion_x_um"),
    lambda p: p["params"].update(bogus_key=p["params"]["lost_motion_x_um"]),
    lambda p: p["params"]["lost_motion_x_um"].update(confidence="guess"),
    lambda p: p["params"]["lost_motion_x_um"].update(unit="mm"),
    lambda p: p["params"]["lost_motion_x_um"].update(note="x"),
    lambda p: p["params"]["lost_motion_x_um"].update(date="20-12-2026"),
    lambda p: p["params"]["lost_motion_x_um"].update(value="big"),
    lambda p: p["params"]["cut_force_k_n_per_mm2"].update(value={"6061": 700.0}),
    lambda p: p["params"]["chatter_lines_hz"].update(value=[1218, "x"]),
    lambda p: p["params"]["deflection_tool_mm_per_n"].update(value=None, confidence="measured"),
])
def test_schema_is_strict(mutate):
    p = {"id": "s", "name": "s", "kind": "router", "controller": "", "params": P.template("router")}
    P.validate_profile(p)
    bad = copy.deepcopy(p)
    mutate(bad)
    with pytest.raises(P.ProfileError):
        P.validate_profile(bad)


def test_ids_are_path_safe(tmp_path):
    for bad in ("../x", "A", "", "a/b", "x" * 70):
        with pytest.raises(P.ProfileError):
            P.create_machine(bad, "n", "router", "", tmp_path)


def test_history_is_append_only(tmp_path):
    P.create_machine("h", "H", "mill", "", tmp_path)
    before = (tmp_path / "h" / "history.jsonl").read_text()
    for v in (10.0, 12.0):
        P.apply_update("h", {"lost_motion_x_um": P.make_param("lost_motion_x_um", v, confidence="measured",
                                                              source="lost-motion-x")}, {"run": str(v)}, "t", tmp_path)
    after = (tmp_path / "h" / "history.jsonl").read_text()
    assert after.startswith(before)
    rows = P.read_history("h", tmp_path)
    assert [r["key"] for r in rows] == [None, "lost_motion_x_um", "lost_motion_x_um"]
    assert rows[1]["before"]["confidence"] == "default" and rows[1]["after"]["value"] == 10.0
    assert rows[2]["before"]["value"] == 10.0 and rows[2]["evidence"] == {"run": "12.0"}


def test_updates_do_not_mutate_arguments(tmp_path):
    p = P.create_machine("im", "I", "router", "", tmp_path)
    snap = copy.deepcopy(p)
    q = P.with_params(p, {"lost_motion_y_um": P.make_param("lost_motion_y_um", 3.3, confidence="measured", source="s")})
    assert p == snap and q["params"]["lost_motion_y_um"]["value"] == 3.3


def test_registry(tmp_path):
    # a fresh root starts with the shipped example (test_profile_files); this one starts with "a"
    P.create_machine("a", "A", "router", "", tmp_path)
    P.create_machine("b", "B", "printer", "klipper", tmp_path)
    with pytest.raises(P.ProfileError):
        P.create_machine("a", "A again", "router", "", tmp_path)
    P.select_machine("b", tmp_path)
    ls = P.list_machines(tmp_path)
    assert [m["id"] for m in ls] == ["a", "b"] and [m["selected"] for m in ls] == [False, True]
    with pytest.raises(P.ProfileError):
        P.select_machine("nope", tmp_path)
    cov = P.coverage(P.load_profile("a", tmp_path))
    assert cov["counts"]["default"] == len(P.keys_for(P.load_profile("a", tmp_path))) and cov["measured_fraction"] == 0


def test_old_profile_gets_new_keys_as_defaults(tmp_path):
    import json
    from learn import profile as P
    prof = P.create_machine("old-one", "Old", "router", root=tmp_path)
    path = P.machine_dir("old-one", tmp_path) / "profile.json"
    data = json.loads(path.read_text())
    dropped = list(P.PRIOR_ART_KEYS)
    for k in dropped:
        data["params"].pop(k)
    path.write_text(json.dumps(data))
    loaded = P.load_profile("old-one", root=tmp_path)
    assert set(loaded["params"]) == set(P.KEYS)
    assert all(loaded["params"][k]["confidence"] == "default" for k in dropped)
    assert json.loads(path.read_text())["params"].keys() == data["params"].keys()  # file untouched
