"""What other CAD programs' STEP files do (found by reading 67 real ones, 2026-12-30)."""
import base64

import pytest

bd = pytest.importorskip("build123d")

from studioapi import stepimport as S


def b64(shape, tmp_path):
    p = tmp_path / "a.step"
    bd.export_step(shape, str(p))
    return base64.b64encode(p.read_bytes()).decode()


def plate(halves=True):
    box = bd.Box(60, 40, 10)
    for x in (-20, 20):
        hole = bd.Pos(x, 0, 0) * bd.Cylinder(4, 12)
        for side in ((-10, 10) if halves else (0,)):
            with bd.SkipClean():
                box = box - (hole & bd.Pos(x, side, 0) * bd.Box(20, 20 if halves else 40, 20))
    return box


def test_a_hole_written_as_two_halves_is_a_hole(tmp_path):
    """SolidWorks writes every hole so. The two halves tie, and the tie compared their bounding boxes: TypeError."""
    part = plate()
    assert sum(1 for f in part.faces() if S._gt(f) == "CYLINDER") >= 4, "the test part has split holes"
    d = S.step_to_draft(b64(part, tmp_path), "a.step")["draft"]
    assert sorted((h["x"], h["y"], round(h["dia"], 3)) for h in d["holes"]) == [(10.0, 20.0, 8.0), (50.0, 20.0, 8.0)]


def test_a_loose_surface_beside_the_part_is_left_out(tmp_path):
    loose = bd.Pos(0, 0, 20) * bd.Face.make_rect(5, 5)
    d = S.step_to_draft(b64(bd.Compound(children=[bd.Solid(plate(False).solid().wrapped), loose]), tmp_path), "a.step")["draft"]
    assert d["thickness"] == 10 and len(d["holes"]) == 2


def test_two_parts_in_one_file_are_said(tmp_path):
    r = S.step_to_draft(b64(bd.Compound(children=[bd.Box(10, 10, 5), bd.Pos(30, 0, 0) * bd.Box(10, 10, 5)]), tmp_path), "a.step")
    assert any("2 separate solids" in s for s in r["skipped"])


def test_a_side_seen_from_behind_is_the_mirror_image(tmp_path):
    lshape = bd.Box(40, 30, 10) - bd.Pos(15, 10, 0) * bd.Box(20, 20, 20)
    a, b = S.Frame(bd, lshape.moved(bd.Location((20, 15, 5))), "+Z"), S.Frame(bd, lshape.moved(bd.Location((20, 15, 5))), "-Z")
    direct = S._silhouette(bd, b.solid, 0.0, b.th)
    assert S._mirrored(S._silhouette(bd, a.solid, 0.0, a.th), a, b).symmetric_difference(direct).area < 1e-6


def test_stray_curves_beside_one_solid_do_not_stop_the_import(tmp_path):
    """io1-tu-203.stp: a solid with curves next to it stopped with "Only shapes with equal or greater dimension...\""""
    import base64
    from studioapi import stepimport
    part = bd.Box(60, 40, 8) - bd.Pos(10, 0, 0) * bd.Cylinder(4, 8)
    f = tmp_path / "s.step"
    bd.export_step(bd.Compound(children=[part.solid(), bd.Edge.make_line((0, 0, 20), (30, 0, 20))]), str(f))
    d = stepimport.step_to_draft(base64.b64encode(f.read_bytes()).decode(), "s.step")["draft"]
    assert [round(h["dia"], 2) for h in d["holes"]] == [8.0] and round(d["thickness"], 2) == 8.0
