"""plan_id survives a browser round trip (JavaScript writes 3.0 as 3) but not a real edit."""
import json
import re

from agentapi.approvals import canonical, digest
from intent import api as IA


def _js_roundtrip(obj) -> object:
    """What JSON.stringify(JSON.parse(x)) does to Python's output: integral floats lose '.0',
    long floats come back at shortest repr."""
    text = json.dumps(obj)
    text = re.sub(r"(?<![\w.])(-?\d+)\.0(?![\d])", r"\1", text)
    return json.loads(text)


def test_plan_fingerprint_survives_js_reserialisation():
    plan = {"plan_id": "", "predicted_time_s": 750.0, "features": [
        {"id": "Pocket1", "depth": 3.0, "segments": [[1.0, 2.5, -3.0, 900.0], [0.1 + 0.2, 1e-7, 2.0]]}],
        "profile_fingerprint": "abc", "tools": ("201",)}
    pid = IA.plan_fingerprint(plan)
    back = _js_roundtrip({**plan, "plan_id": pid})
    assert back["predicted_time_s"] == 750 and isinstance(back["predicted_time_s"], int)
    assert IA.plan_fingerprint(back) == pid
    back["features"][0]["depth"] = 3.5  # a real change is still caught
    assert IA.plan_fingerprint(back) != pid


def test_canonical_numbers():
    assert canonical({"b": 3.0, "a": [1.0, 0.30000000000000004]}) == '{"a":[1,0.3],"b":3}'
    assert digest({"x": 2}) == digest({"x": 2.0})
    assert digest({"x": 2.0}) != digest({"x": 2.001})
