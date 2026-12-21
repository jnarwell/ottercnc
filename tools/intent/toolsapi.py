"""GET /api/tools: the one tool library (cam/tools.py), for Studio's pickers and for agents.

The UI used to carry its own table and disagreed with it (audit 1, C8: T201 shown as 2-flute;
cam/tools.py, which the solver and the chip-load maths use, says 3). This is the only source.
"""
from __future__ import annotations

from cam.tools import TOOLS, Tool
from intent import spec as SP

INCH = 25.4


def _frac(mm: float) -> str:
    for d in (2, 4, 8, 16, 32, 64):
        n = mm / INCH * d
        if abs(n - round(n)) < 1e-3:
            k = round(n)
            return f'{k}/{d}"' if k % d else f'{k // d}"'
    return f"{mm:g} mm"


def describe(t: Tool) -> dict:
    cuts = [k for k in SP.KINDS
            if (t.kind == "vee" and k in ("engrave", "vcarve", "chamfer"))
            or (t.kind == "flat" and k not in SP.VEE_ONLY)]   # ball: not planned by the solver yet
    shape = f"{t.angle:g}° V" if t.kind == "vee" else t.kind
    return {"key": t.key, "name": t.name, "kind": t.kind, "dia_mm": t.dia, "flutes": t.flutes,
            "flute_len_mm": t.flute_len, "angle_deg": t.angle or None,
            "label": f"T{t.key} · {_frac(t.dia)} {t.flutes}FL {shape}",
            "chart": {"feed_mm_min": t.feed, "plunge_mm_min": t.plunge, "doc_mm": t.doc, "stepover": t.stepover,
                      "material": "6061", "source": "cam/tools.py (Carbide 3D Shapeoko chart, scaled)"},
            "plans": cuts}


def tools() -> list[dict]:
    return [describe(t) for t in TOOLS.values()]


def handle(app, method: str, path: str, query: dict, body, agent: str | None):
    if method == "GET" and path.rstrip("/") == "/api/tools":
        return 200, {"tools": tools(), "source": "tools/cam/tools.py"}
    if method == "GET" and path.startswith("/api/tools/"):
        key = path[len("/api/tools/"):]
        if key not in TOOLS:
            return 404, {"error": f"no tool {key!r}"}
        return 200, describe(TOOLS[key])
    return None
