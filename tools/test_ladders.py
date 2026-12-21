from pathlib import Path

import pytest

from cam import gcode, ladders


def test_ramp_slot_goes_from_surface_to_depth_and_back_up(tmp_path: Path):
    mv = ladders.ramp_slot(48.0, 92.0, 164.0, 2.0, 900.0)
    m = ladders.write_job(tmp_path / "j", "j", mv, "201", {"max_depth": 2.0})
    segs = gcode.parse((tmp_path / "j" / "job.nc").read_text())
    assert min(s.z for s in segs) == pytest.approx(-2.0)
    assert segs[-1].z == ladders.SAFE_Z and all(s.x == 48.0 for s in segs)
    assert m["tool"] == "201"


def test_refuses_bad_geometry_and_declared_depth(tmp_path: Path):
    with pytest.raises(ValueError):
        ladders.ramp_slot(0, 10, 5, 1.0, 900)
    with pytest.raises(ValueError):
        ladders.write_job(tmp_path / "k", "k", ladders.ramp_slot(0, 0, 10, 2.0, 900), "201", {"max_depth": 1.0})


def test_steel_ladder_rows_ascend_and_pause_between_rows(tmp_path: Path):
    m = ladders.write_steel_job(tmp_path / "s", "s", 10.0, 10.0, 1.5, "mild steel", (150.0, 100.0))
    text = (tmp_path / "s" / "job.nc").read_text()
    depths = sorted({c["depth_mm"] for c in m["cells"]})
    assert depths == [0.05, 0.1, 0.2, 0.3, 0.5]
    assert text.count("\nM0") == len(depths) - 1 == m["pauses"]
    segs = gcode.parse(text)
    assert min(s.z for s in segs) == pytest.approx(-0.5)
    feeds = sorted({c["feed"] for c in m["cells"]})
    assert feeds == [327, 655, 982]


def test_thin_plate_drops_the_deep_rows_and_too_thin_refuses(tmp_path: Path):
    m = ladders.write_steel_job(tmp_path / "t", "t", 10.0, 10.0, 0.6, "mild steel", (150.0, 100.0))
    assert max(c["depth_mm"] for c in m["cells"]) == 0.3
    with pytest.raises(ValueError):
        ladders.write_steel_job(tmp_path / "u", "u", 10.0, 10.0, 0.3, "mild steel", (150.0, 100.0))


def test_each_pause_comes_after_a_rows_last_slot_with_the_tool_up(tmp_path: Path):
    m = ladders.write_steel_job(tmp_path / "s", "s", 10.0, 10.0, 1.5, "mild steel", (150.0, 100.0))
    lines = (tmp_path / "s" / "job.nc").read_text().splitlines()
    segs_before = []
    for i, ln in enumerate(lines):
        if ln == "M0":
            done = gcode.parse("\n".join(lines[:i]) + "\n")
            last = done[-1]
            assert last.z == ladders.SAFE_Z
            row = [c for c in m["cells"] if abs(c["y"] - last.y) < 1e-6]
            assert last.x == pytest.approx(max(c["x1"] for c in row))  # the row's last slot
            segs_before.append(i)
    assert len(segs_before) == 4


def test_dfm_report_passes_the_runners_own_check(tmp_path: Path):
    from jobrun import dfm_status
    ladders.write_job(tmp_path / "a", "a", ladders.ramp_slot(0, 0, 10, 1.0, 900), "201", {"max_depth": 1.0})
    ladders.write_steel_job(tmp_path / "b", "b", 10.0, 10.0, 1.5, "mild steel", (150.0, 100.0))
    assert dfm_status(tmp_path / "a")[0] and dfm_status(tmp_path / "b")[0]


def test_chatter_map_has_every_dial_twice_in_a_shuffled_order_with_a_prompt_each(tmp_path: Path):
    from jobrun import dfm_status, pause_lines, pause_notes
    m = ladders.write_chatter_map(tmp_path / "c", "c", 141.5, 169.9, 3.01)
    dials = [s["dial"] for s in m["slots"]]
    assert sorted(dials) == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6] and dials != sorted(dials)
    text = (tmp_path / "c" / "job.nc").read_text()
    notes = pause_notes(text)
    assert len(pause_lines(text)) == 12 and all(f"DIAL {d}" in notes[n] for d, n in zip(dials, sorted(notes)))
    segs = gcode.parse(text)
    assert min(s.z for s in segs) == pytest.approx(-2.0) and max(s.x for s in segs) <= 141.5
    assert dfm_status(tmp_path / "c")[0]



def test_chatter_map_stays_in_one_band_along_the_left_edge():
    m = ladders.chatter_map(286.05, 178.05)
    xs = sorted({s["x"] for s in m["slots"]})
    assert len(xs) == 6 and xs[-1] + 3.175 < 75  # a 6-column band at the left edge
    by_col = {}
    for s in m["slots"]:
        by_col.setdefault(s["x"], []).append(s)
    for col in by_col.values():  # two slots per column, not overlapping
        a, b = sorted(col, key=lambda s: s["y0"])
        assert a["y1"] + 6.35 <= b["y0"] + 1e-9
    assert m["slots"][0]["y1"] - m["slots"][0]["y0"] > 70
