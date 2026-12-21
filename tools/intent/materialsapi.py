"""GET /api/materials: the materials library (intent/spec.py MATERIALS) with each value's source
and confidence, for Studio's material picker and for agents."""
from __future__ import annotations

from intent import spec as SP


def materials() -> list[dict]:
    return [SP.material_dict(m) for m in SP.MATERIALS.values()]


def handle(app, method: str, path: str, query: dict, body, agent: str | None):
    if method == "GET" and path.rstrip("/") == "/api/materials":
        return 200, {"materials": materials(), "source": "tools/intent/spec.py"}
    if method == "GET" and path.startswith("/api/materials/"):
        key = path[len("/api/materials/"):].replace("%20", " ")
        if key not in SP.MATERIALS:
            return 404, {"error": f"no material {key!r}"}
        return 200, SP.material_dict(SP.MATERIALS[key])
    return None
