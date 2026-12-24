"""studioapi/configure.py: a model's sizes, spindles and add-ons become concrete profile values, and
changing a machine's configuration later rewrites them (a measured value is kept)."""
import copy
import json

import pytest

from learn import profile as P
from studioapi import configure as CF
from studioapi import probe as PB
from studioapi import profiles as PR

SRC = "https://example.com/spec says so"


def _model():
    prof = {"schema_version": 1, "id": "box-m", "name": "Box M (reference)", "kind": "router", "controller": "Grbl",
            "params": P.template("router")}
    prof["params"]["travel_x_mm"] = P.make_param("travel_x_mm", 500.0, confidence="estimated", source=SRC, date="2026-12-21")
    return {"format": PR.FORMAT, "version": PR.VERSION, "exported": "2026-12-21", "profile": prof, "equipment": [],
            "notes": "", "sources": [],
            "configure": {"model": "Box", "sub": "Maker", "axes": [
                {"key": "size", "options": [
                    {"value": "m", "title": "M", "id": "box-m", "name": "Box M (reference)", "short": "Box M",
                     "footprint_mm": [500, 400],
                     "params": {"travel_x_mm": {"value": 500.0, "source": SRC}, "travel_y_mm": {"value": 400.0, "source": SRC}}},
                    {"value": "l", "title": "L", "id": "box-l", "name": "Box L", "short": "Box L",
                     "params": {"travel_x_mm": {"value": 900.0, "source": SRC}, "travel_y_mm": {"value": 800.0, "source": SRC}}}]},
                {"key": "spindle", "default": "router", "options": [
                    {"value": "router", "title": "Router",
                     "params": {"spindle_max_rpm": {"value": 30000.0, "source": SRC},
                                "spindle_dial_rpm": {"value": {"1": 10000.0, "2": 30000.0}, "source": SRC}}},
                    {"value": "vfd", "title": "VFD", "when": {"size": ["l"]},
                     "params": {"spindle_max_rpm": {"value": 24000.0, "source": SRC}, "spindle_power_w": {"value": 1500.0, "source": SRC}},
                     "facts": [{"what": "min_rpm", "value": 8000, "source": SRC}]}]},
                {"key": "addons", "multi": True, "options": [
                    {"value": "setter", "title": "Tool setter", "probe": "bitsetter", "equipment": ["tool_sensor"]},
                    {"value": "plate", "title": "Touch plate", "probe": "touch-plate", "equipment": ["touch_plate"]},
                    {"value": "none", "title": "None of these", "only": True}]}]}}


def test_a_size_sets_the_id_name_and_travel():
    r = CF.resolve(_model(), {"size": "l", "addons": []})
    prof = r["file"]["profile"]
    assert prof["id"] == "box-l" and prof["name"] == "Box L" and r["short"] == "Box L"
    assert prof["params"]["travel_x_mm"]["value"] == 900.0
    assert prof["params"]["travel_x_mm"]["confidence"] == "estimated" and SRC in prof["params"]["travel_x_mm"]["source"]
    assert "configure" not in r["file"] and r["file"]["configuration"]["choice"] == {"size": "l", "spindle": "router", "addons": []}
    P.validate_profile(copy.deepcopy(prof))


def test_a_missing_answer_with_no_default_is_refused_and_unknown_values_too():
    with pytest.raises(CF.ConfigError, match="size"):
        CF.resolve(_model(), {})
    with pytest.raises(CF.ConfigError):
        CF.resolve(_model(), {"size": "xxl"})
    with pytest.raises(CF.ConfigError, match="spindle"):
        CF.resolve(_model(), {"size": "m", "spindle": "vfd"})   # the VFD is sold only with L


def test_an_owned_key_the_choice_does_not_set_goes_back_to_the_template():
    r = CF.resolve(_model(), {"size": "l", "spindle": "vfd"})
    p = r["file"]["profile"]["params"]
    assert p["spindle_dial_rpm"] == P.template("router")["spindle_dial_rpm"], "no router dial on a VFD"
    assert p["spindle_max_rpm"]["value"] == 24000.0 and p["spindle_power_w"]["value"] == 1500.0
    assert r["facts"] == [{"axis": "spindle", "option": "vfd", "what": "min_rpm", "value": 8000, "source": SRC}]


def test_add_ons_give_the_probe_entry_and_equipment():
    r = CF.resolve(_model(), {"size": "m", "addons": ["setter", "plate"]})
    assert r["probe"] == "bitsetter" and r["equipment"] == ["tool_sensor", "touch_plate"]
    assert CF.resolve(_model(), {"size": "m", "addons": ["none"]})["probe"] == "none"


def test_a_value_without_a_source_url_is_refused():
    d = _model()
    d["configure"]["axes"][0]["options"][1]["params"]["travel_x_mm"]["source"] = "memory"
    with pytest.raises(CF.ConfigError, match="source"):
        CF.resolve(d, {"size": "l"})


def test_public_has_no_params():
    pub = CF.public(_model())
    assert pub["model"] == "Box" and [a["key"] for a in pub["axes"]] == ["size", "spindle", "addons"]
    assert all("params" not in o for a in pub["axes"] for o in a["options"])
    assert pub["axes"][0]["options"][0]["footprint_mm"] == [500, 400]


def test_changing_the_configuration_rewrites_owned_values_and_keeps_measured_ones(tmp_path, monkeypatch):
    d = _model()
    monkeypatch.setattr(CF, "library_files", lambda: {"box-m": d})
    r = CF.resolve(d, {"size": "m"})
    prof = PR.import_file(r["file"], tmp_path, event="example")
    CF.save(prof["id"], r["file"]["configuration"], tmp_path)
    assert CF.model_of(prof["id"], tmp_path) == ("box-m", {"size": "m", "spindle": "router", "addons": []})
    # travel Y measured on this machine: a new size must not overwrite it
    P.apply_update(prof["id"], {"travel_y_mm": P.make_param("travel_y_mm", 401.5, confidence="measured", source="travel-check")},
                   {"event": "test"}, "learn", tmp_path)
    out = CF.apply(prof["id"], "box-m", {"size": "l", "spindle": "vfd", "addons": ["setter"]}, tmp_path)
    after = P.load_profile(prof["id"], tmp_path)["params"]
    assert after["travel_x_mm"]["value"] == 900.0 and after["spindle_max_rpm"]["value"] == 24000.0
    assert after["travel_y_mm"]["value"] == 401.5 and out["kept"] == ["travel_y_mm"]
    assert "travel_x_mm" in out["changed"] and out["short"] == "Box L"
    assert PB.get(prof["id"], tmp_path)["kind"] == "bitsetter"
    assert CF.load(prof["id"], tmp_path)["choice"]["size"] == "l"
    ev = [r for r in P.read_history(prof["id"], tmp_path) if (r.get("evidence") or {}).get("event") == "configuration"]
    assert ev and ev[0]["evidence"]["choice"]["spindle"] == "vfd"
    # a value the new choice leaves the same is not rewritten (the history had "no change" lines)
    again = CF.apply(prof["id"], "box-m", {"size": "l", "spindle": "vfd", "addons": ["setter"]}, tmp_path)
    assert again["changed"] == []


def test_a_machine_added_before_configurations_is_found_by_the_preset_it_came_from(tmp_path, monkeypatch):
    d = _model()
    monkeypatch.setattr(CF, "library_files", lambda: {"box-m": d})
    plain = {k: v for k, v in d.items() if k != "configure"}
    prof = PR.import_file(plain, tmp_path, event="example")
    assert CF.model_of(prof["id"], tmp_path) == ("box-m", {"size": "m"})


def test_a_router_cannot_take_a_mill_configuration(tmp_path, monkeypatch):
    d = _model()
    mill = copy.deepcopy(d)
    mill["profile"]["kind"] = "mill"
    mill["profile"]["params"] = P.template("mill")
    monkeypatch.setattr(CF, "library_files", lambda: {"box-m": d, "mill-x": mill})
    prof = PR.import_file({k: v for k, v in d.items() if k != "configure"}, tmp_path, event="example")
    with pytest.raises(CF.ConfigError, match="router"):
        CF.apply(prof["id"], "mill-x", {"size": "m"}, tmp_path)


def test_the_record_travels_in_the_profile_file(tmp_path):
    d = _model()
    r = CF.resolve(d, {"size": "l"})
    prof = PR.import_file(r["file"], tmp_path, event="example")
    CF.save(prof["id"], r["file"]["configuration"], tmp_path)
    f = PR.export_file(prof["id"], tmp_path)
    assert f["configuration"]["choice"]["size"] == "l"
    other = tmp_path / "other"
    again = PR.import_file(json.loads(json.dumps(f)), other)
    assert CF.load(again["id"], other)["choice"]["size"] == "l"
