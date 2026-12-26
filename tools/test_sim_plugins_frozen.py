"""Plugin controller simulators are found by import, not by their .py file (simmachine.controllers).

The packaged app (PyInstaller) carries tools/ compiled, with no controllers/sim_*.py on disk. Build
29's plugin() checked for the file, so in the app every plugin machine ran on the stand-in SimGrbl:
the X-Carve Pro picked in setup homed back-right like a Shapeoko (MPos -3 mm, "At limit X+ Y+ Z+").
Reported by the release session 2026-12-26 from the downloaded build 29 dmg.
"""
from __future__ import annotations

import pytest

from simmachine import build, controllers


@pytest.fixture
def no_source_files(tmp_path, monkeypatch):
    """controllers/ as the packaged app has it: data files only, no sim_*.py."""
    (tmp_path / "LICENSE").write_text("")
    monkeypatch.setattr(controllers, "CONTROLLERS_DIR", tmp_path)


def test_plugin_found_without_its_source_file(no_source_files):
    mod = controllers.plugin("grbl_xcp")
    assert mod is not None and mod.__name__ == "controllers.sim_grbl_xcp"
    assert controllers.families().get("grbl_xcp") == "controllers/sim_grbl_xcp.py"


def test_xcarve_homes_front_left_without_source_files(no_source_files):
    import time
    from test_simmachine import _say
    b = build.bench_for("x-carve-pro-4x4")
    assert b.controller_how == "controllers/sim_grbl_xcp.py", b.controller_how
    t = b.grbl
    try:
        _say(t, b"$H\n")
        for _ in range(100):
            st = _say(t, b"?", until=b"<")
            if st and st[-1].startswith(b"<Idle"):
                break
            time.sleep(0.05)
        mpos = [float(v) for v in st[-1].split(b"MPos:")[1].split(b"|")[0].split(b",")]
        assert mpos == pytest.approx([-1217.2, -1217.2, -2.0], abs=0.03)   # front-left-top, not (-3, -3, -3)
    finally:
        t.close()


def test_unknown_family_is_still_none(no_source_files):
    assert controllers.plugin("no_such_family") is None
    assert controllers.plugin("../evil") is None
