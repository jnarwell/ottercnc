"""--sim with and without a machine kind (the desktop app passes a bare --sim)."""
from gserve import _sim_kind


def test_sim_kind():
    assert _sim_kind(["gserve.py"]) is None
    assert _sim_kind(["gserve.py", "--port", "1", "--sim"]) == "grbl"
    assert _sim_kind(["gserve.py", "--sim", "--ideal"]) == "grbl"
    assert _sim_kind(["gserve.py", "--sim", "haas", "--port", "2"]) == "haas"
