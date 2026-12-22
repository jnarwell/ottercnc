"""Typed MCP inputs (audit 1, C10): they describe what the server validates."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentapi import schemas as S
from intent import spec as SP

HERE = Path(__file__).resolve().parent


def test_audit_default_job_round_trips_through_the_schema():
    d = json.loads((HERE / "intent" / "audit_default_job.json").read_text())
    js = S.JobSpec.model_validate(d)
    SP.from_dict(S.spec_json(js))  # what the MCP tool sends, the server accepts


def test_schema_enums_match_the_server():
    assert set(S.Kind.__args__) == set(SP.KINDS)
    assert set(S.Priority.__args__) == set(SP.PRIORITIES)
    assert set(S.Pin.model_fields) == set(SP.PIN_KEYS)


def test_profile_options_and_pins_serialise_like_the_api():
    f = S.Feature.model_validate({"id": "P", "kind": "profile", "geometry": {"rect": [0, 0, 20, 10]}, "depth": 3,
                                  "options": {"side": "outside", "tabs": {"count": 2, "width": 4, "height": 1},
                                              "lead": {"in": "ramp", "out": "retrace"}},
                                  "pin": {"tool": "201", "dial": 3}})
    js = S.JobSpec(stock=S.Stock(x=40, y=30, z=4), tools=["201"], features=[f])
    out = S.spec_json(js)
    assert out["features"][0]["options"]["lead"] == {"in": "ramp", "out": "retrace"}
    SP.from_dict(out)
    with pytest.raises(ValidationError):
        S.Feature.model_validate({"id": "P", "kind": "pocket", "pin": {"spindle": 3}})
    with pytest.raises(ValidationError):
        S.Feature.model_validate({"id": "P", "kind": "drill"})


def test_motion_params_per_action():
    assert S.motion_body("home", None) == {}
    assert S.motion_body("jog", S.MotionParams(axis="X", dist=-1.0)) == {"axis": "X", "dist": -1.0}
    with pytest.raises(ValueError, match="jog needs dist"):
        S.motion_body("jog", S.MotionParams(axis="X"))
    with pytest.raises(ValueError, match="home does not take"):
        S.motion_body("home", S.MotionParams(axis="X"))
    with pytest.raises(ValidationError):
        S.MotionParams(mode="fast")


def test_cam_document_keeps_ui_fields():
    d = {"version": 1, "name": "x", "units": "mm", "setups": [{"stock": {"x": 1}, "features": [
        {"id": "a", "kind": "pocket", "sketch": {"pts": [[0, 0]]}}], "wcs": "G54"}]}
    out = S.CamDocument.model_validate(d).model_dump(exclude_none=True)
    assert out == d


def test_target_note_warns_on_the_live_port():
    from agentapi.client import is_live, target_note
    assert "LIVE" in target_note("http://localhost:8765") and is_live("http://localhost:8765")
    assert "LIVE" not in target_note("http://localhost:8796")
    from agentapi.client import NO_STUDIO_URL
    note = target_note(NO_STUDIO_URL)  # hunt 2: "talks to Studio at http://localhost:9" leaked a placeholder
    assert "localhost:9" not in note and "OtterCNC" in note and "Studio" not in note
