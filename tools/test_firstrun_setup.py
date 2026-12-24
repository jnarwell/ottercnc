"""First run and Add a machine (studio/js/flows/firstrun.js, machine.js): where the answers go.

The simulator on a fresh install starts with no measurements; the shop list is one list (settings
"equipment" and every machine's Learn state); the tool library is the cutters picked; the main
material is a setting; a library preset added over USB keeps its specs; errors read as sentences.
"""
from __future__ import annotations

import pytest

from agentapi.testing import req, sim_app_server


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """A true first run: no settings file, an empty machines folder."""
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    with sim_app_server(tmp_path) as (port, app):
        app.machines_root = tmp_path / "machines"
        app.machines_root.mkdir()
        yield port, app


def test_simulator_on_a_fresh_install_shows_no_borrowed_measurements(fresh):
    port, _ = fresh
    code, s = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    assert code == 200
    mid = s["added"]
    code, prof = req(port, "GET", f"/api/learn/{mid}/profile")
    assert code == 200
    measured = [k for k, v in prof["params"].items() if v.get("confidence") == "measured"]
    assert measured == [], f"the fresh simulator shows measurements it never made: {measured}"


def test_shop_list_is_one_list(fresh):
    port, _ = fresh
    _, s = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    mid = s["added"]
    code, st = req(port, "POST", "/api/studio/settings", {"equipment": ["calipers", "dial_indicator", "not_a_thing"]})
    assert code == 200 and st["equipment"] == ["calipers", "dial_indicator"]
    _, learn = req(port, "GET", f"/api/learn/{mid}/state")
    assert sorted(learn["equipment_owned"]) == ["calipers", "dial_indicator"]
    # and Learn writes back to the same list
    code, _ = req(port, "POST", f"/api/learn/{mid}/equipment", {"owned": ["calipers", "camera"]})
    assert code == 200
    _, st2 = req(port, "GET", "/api/studio/settings")
    assert sorted(st2["equipment"]) == ["calipers", "camera"]


def test_tool_library_is_what_was_picked(fresh):
    port, _ = fresh
    code, r = req(port, "POST", "/api/tools/shelf", {"keys": ["102", "302"]})
    assert code == 200
    _, t = req(port, "GET", "/api/tools")
    assert sorted(t["library"]) == ["102", "302"]
    code, _ = req(port, "POST", "/api/tools/shelf", {"keys": ["999999"]})
    assert code == 400
    # Machines > Equipment on hand: one cutter on or off, the rest of the shelf as it is
    code, r = req(port, "POST", "/api/tools/shelf", {"add": ["201"]})
    assert code == 200 and sorted(r["library"]) == ["102", "201", "302"]
    code, r = req(port, "POST", "/api/tools/shelf", {"remove": ["102"]})
    assert code == 200 and sorted(r["library"]) == ["201", "302"]


def test_main_material_is_a_setting(fresh):
    port, _ = fresh
    code, st = req(port, "POST", "/api/studio/settings", {"material": "6061"})
    assert code == 200 and st["material"] == "6061"
    code, st = req(port, "POST", "/api/studio/settings", {"material": None})
    assert code == 200 and st["material"] is None
    code, _ = req(port, "POST", "/api/studio/settings", {"material": "x" * 99})
    assert code == 400


def test_library_preset_keeps_its_short_name(fresh):
    port, _ = fresh
    code, s = req(port, "POST", "/api/studio/machines", {"from": "library", "key": "shapeoko-4-xl", "name": "Shapeoko 4 XL"})
    assert code == 200
    m = next(m for m in s["machines"] if m["id"] == s["added"])
    assert m["name"] == "Shapeoko 4 XL" and m["connection"]["kind"] == "profile-only"


def test_preset_added_over_usb_keeps_its_specs(fresh):
    port, _ = fresh
    code, s = req(port, "POST", "/api/studio/machines",
                  {"from": "serial", "port": "/dev/cu.fake", "firmware": "grbl", "key": "shapeoko-4-xl", "name": "Shapeoko 4 XL"})
    assert code == 200, s
    m = next(m for m in s["machines"] if m["id"] == s["added"])
    assert m["connection"] == {"kind": "serial", "port": "/dev/cu.fake", "firmware": "grbl"} or m["connection"]["kind"] == "serial"
    _, prof = req(port, "GET", f"/api/learn/{s['added']}/profile")
    assert prof["params"]["travel_x_mm"]["value"] > 800, "the Shapeoko 4 XL's published travel, not a template"


def test_plain_sentences():
    from controllers import haas
    from studioapi import discover as D
    import urllib.error
    w = D.bridge_words("10.0.0.9", 7781, urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")))
    assert "urlopen" not in w and "Errno" not in w and w.endswith(".")
    src = open(haas.__file__).read()
    assert "turn MTConnect on ({ENABLE_HELP" not in src


def test_a_preset_added_first_keeps_its_published_specs_when_the_simulator_is_added(fresh):
    """The simulator's model id (shapeoko4xl) matches the preset's (shapeoko-4-xl) once dashes go:
    only the shipped example is reset to typical values, never a preset the person added."""
    port, _ = fresh
    _, s = req(port, "POST", "/api/studio/machines", {"from": "library", "key": "shapeoko-4-xl"})
    pid = s["added"]
    _, before = req(port, "GET", f"/api/learn/{pid}/profile")
    req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    _, after = req(port, "GET", f"/api/learn/{pid}/profile")
    assert after["params"]["travel_x_mm"]["value"] == before["params"]["travel_x_mm"]["value"]
