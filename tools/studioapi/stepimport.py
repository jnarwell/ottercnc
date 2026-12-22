"""STEP -> a 2.5D draft (studioapi/draft.py's format), with build123d (OpenCascade) when installed
(`uv sync --extra step`). The part is laid flat as modelled (Z up), then:
  - thickness   = its Z extent;
  - outline     = the outer wire of a section just above the bottom face;
  - holes       = circular inner wires of that section (through holes);
  - pockets     = upward-facing planar faces below the top: depth = top - face Z, outline = the
                  face's outer wire (circular ones become blind holes);
  - inner non-circular through cut-outs become pockets cut to full depth.
What does not fit 2.5D (undercuts, slopes, fillets) is listed in "skipped" so nobody is misled.
"""
from __future__ import annotations

import base64
import os
import tempfile

MAX_BYTES = 30_000_000
TOL = 1e-3


class StepError(ValueError):
    pass


def _gt(shape) -> str:
    g = shape.geom_type
    return str(getattr(g, "name", g)).upper()


def _pts(wire, n: int = 64) -> list[list[float]]:
    edges_pts = []
    for e in wire.edges():
        k = 2 if _gt(e) == "LINE" else max(4, n // max(1, len(wire.edges())))
        for i in range(k):
            p = e.position_at(i / k)
            edges_pts.append([round(p.X, 4), round(p.Y, 4)])
    return edges_pts


def _circle(wire):
    es = wire.edges()
    if len(es) == 1 and _gt(es[0]) == "CIRCLE":
        c = es[0].arc_center
        return round(c.X, 4), round(c.Y, 4), round(es[0].radius * 2, 4)
    return None


def step_to_draft(data_b64, name: str) -> dict:
    if not isinstance(data_b64, str):
        raise StepError("data_b64: the file as base64")
    raw = base64.b64decode(data_b64, validate=False)
    if not raw or len(raw) > MAX_BYTES:
        raise StepError(f"the file is empty or over {MAX_BYTES // 1_000_000} MB")
    # a STEP file is text that opens with ISO-10303-21 and ends with END-ISO-10303-21; OCCT reads a
    # damaged one as an empty shape, which then said "no thickness" (round 2, m8)
    head = raw[:64].lstrip()
    if not head.startswith(b"ISO-10303-21"):
        raise StepError(f"{name} is not a STEP file (it does not start with ISO-10303-21)")
    if b"END-ISO-10303-21" not in raw[-4096:]:
        raise StepError(f"{name} is cut short or damaged (it has no END-ISO-10303-21): save it again from the CAD program")
    try:
        import build123d as bd
    except ImportError as exc:
        raise StepError("STEP import needs the optional STEP support: in tools/, run `uv sync --extra step`") from exc
    fd, tmp = tempfile.mkstemp(suffix=".step")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        try:
            shape = bd.import_step(tmp)
        except Exception as exc:  # noqa: BLE001 - OCCT raises many kinds
            raise StepError(f"could not read this STEP file: {exc}") from exc
    finally:
        os.unlink(tmp)
    if not shape.faces():
        raise StepError(f"{name} has no solid in it: export the part as a solid (not only sketches or curves)")
    bb = shape.bounding_box()
    shape = shape.moved(bd.Location((-bb.min.X, -bb.min.Y, -bb.min.Z)))
    bb = shape.bounding_box()
    th = round(bb.max.Z - bb.min.Z, 4)
    if th <= 0:
        raise StepError("the part has no thickness")
    # 2.5D means cut from a plate: a flat face on the bottom and one on the top. A part without
    # both (a sphere, a lofted or turned shape) cannot be planned, so no part is made from it.
    flat = [f for f in shape.faces() if _gt(f) == "PLANE"]
    bottom = any(f.normal_at().Z < -1 + TOL and abs(f.center().Z) < TOL for f in flat)
    top = any(f.normal_at().Z > 1 - TOL and abs(f.center().Z - th) < TOL for f in flat)
    if not (bottom and top):
        raise StepError(f"{name} is not a 2.5D part: it has no flat {'top or bottom' if not (bottom or top) else ('bottom' if not bottom else 'top')}. "
                        "OtterCNC plans parts cut from a plate (flat floors, straight walls). "
                        "Export a flat version of the part, or a DXF of its outline")
    sec = shape.intersect(bd.Plane.XY.offset(min(0.05, th / 10)))
    faces = sec.faces() if sec else []
    if not faces:
        raise StepError("no cross-section at the bottom: is this a solid?")
    big = max(faces, key=lambda f: f.area)
    # no material: a STEP file names none, and the job keeps the one the person picks (round 2, m4)
    draft = {"thickness": th, "outline": {"polygon": _pts(big.outer_wire())},
             "holes": [], "pockets": [], "slots": [], "text": []}
    skipped = []
    for w in big.inner_wires():
        c = _circle(w)
        if c:
            draft["holes"].append({"x": c[0], "y": c[1], "dia": c[2], "depth": th})
        else:
            draft["pockets"].append({"polygon": _pts(w), "depth": th})
    for f in shape.faces():
        if _gt(f) != "PLANE":
            if _gt(f) not in ("CYLINDER",):
                skipped.append(f"{_gt(f).lower()} face")
            continue
        nz = f.normal_at().Z
        z = f.center().Z
        if nz > 1 - TOL and TOL < z < th - TOL:
            c = _circle(f.outer_wire())
            if c:
                draft["holes"].append({"x": c[0], "y": c[1], "dia": c[2], "depth": round(th - z, 4)})
            else:
                draft["pockets"].append({"polygon": _pts(f.outer_wire()), "depth": round(th - z, 4)})
        elif TOL < abs(nz) < 1 - TOL:
            skipped.append("sloped face")
    return {"name": name, "draft": draft, "bbox": [round(bb.max.X, 3), round(bb.max.Y, 3), th],
            "skipped": sorted(set(skipped))}
