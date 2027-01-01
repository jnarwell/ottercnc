"""Work only the page's code does, asked for by an agent: reading an SVG, DXF or STL file into a part.

OtterCNC reads those three formats in the page (studio/js/ws/importers.js parseSVG / parseDXF,
studio/js/views/part_import.js parseSTL, draftFromPolys, draftFromMesh); the server has no reader of
its own, and a second one would drift from the page's. So an agent's import is handed to the open
OtterCNC window, which runs the same functions its Part step runs on a dropped file
(studio/js/ui/page_work.js) and hands the draft back. The draft then becomes the job's part through
the route the page itself uses (POST /api/jobs/<job>/draft), so one path turns geometry into features.

  agent:
    POST /api/page/import {name, data_b64, thickness_mm?, units?, artwork?}   -> {draft, notes, units_question?}
  page (the person's window, no agent header; agents are refused):
    GET  /api/page/work[?wait=s]                                   the next piece of work (long poll)
    POST /api/page/result {id, ok, result | error}

The page window is always there in the desktop app; with no window open (a server started by hand
and no browser on it), the import says so instead of waiting.
"""
from __future__ import annotations

import base64
import itertools
import threading
import time
from collections import deque

KINDS = ("svg", "dxf", "stl")
PAGE_GONE_S = 45.0
WORK_WAIT_S = 30.0
MAX_WAIT_S = 30.0
MAX_BYTES = 30_000_000
PAGE_ONLY = "the page takes its work here; an assistant imports with POST /api/page/import"


class PageRelay:
    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._work: deque = deque()
        self._results: dict[str, dict] = {}
        self._ids = itertools.count(1)
        self.page_poll = 0.0

    def page_open(self) -> bool:
        return time.time() - self.page_poll < PAGE_GONE_S

    def take(self, wait: float) -> dict | None:
        end = time.monotonic() + min(max(wait, 0.0), MAX_WAIT_S)
        with self._cv:
            self.page_poll = time.time()
            while not self._work:
                left = end - time.monotonic()
                if left <= 0:
                    return None
                self._cv.wait(left)
                self.page_poll = time.time()
            return self._work.popleft()

    def result(self, wid: str, body: dict) -> None:
        with self._cv:
            self._results[str(wid)] = body
            self._cv.notify_all()

    def ask(self, work: dict, wait_s: float = WORK_WAIT_S) -> tuple[int, dict]:
        if not self.page_open():
            return 409, {"error": "no OtterCNC window is open: SVG, DXF and STL files are read by OtterCNC's own "
                                  "window (open OtterCNC), or import the part as STEP (studio_step_import)"}
        wid = str(next(self._ids))
        item = {"id": wid, **work}
        end = time.monotonic() + wait_s
        with self._cv:
            self._work.append(item)
            self._cv.notify_all()
            while wid not in self._results:
                left = end - time.monotonic()
                if left <= 0:
                    try:
                        self._work.remove(item)
                    except ValueError:
                        pass
                    break
                self._cv.wait(left)
            res = self._results.pop(wid, None)
        if res is None:
            return 504, {"error": "the OtterCNC window did not read the file in time"}
        if not res.get("ok"):
            return 422, {"error": str(res.get("error") or "the file could not be read")}
        return 200, res.get("result") or {}


def import_work(b: dict) -> dict:
    """The agent's import request, checked: {kind, name, data_b64, thickness_mm?, units?}."""
    name = str(b.get("name") or "").strip()[:200]
    if not name:
        raise ValueError("name: the file's name (its extension says what it is: .svg, .dxf or .stl)")
    kind = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if kind not in KINDS:
        raise ValueError(f"{name}: this reads SVG, DXF and STL (STEP: studio_step_import; G-code: studio_gcode_import)")
    data = b.get("data_b64")
    if not isinstance(data, str) or not data:
        raise ValueError("data_b64: the file as base64")
    try:
        raw = base64.b64decode(data, validate=False)
    except ValueError as exc:
        raise ValueError(f"data_b64 is not base64: {exc}") from None
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError(f"the file is empty or over {MAX_BYTES // 1_000_000} MB")
    th = b.get("thickness_mm")
    if kind in ("svg", "dxf"):
        if isinstance(th, bool) or not isinstance(th, (int, float)) or not 0.5 <= th <= 100:
            raise ValueError("thickness_mm: a drawing has no thickness; give the plate thickness the part is cut from "
                             "(0.5 to 100 mm, as the Part step asks)")
    elif th is not None:
        raise ValueError("thickness_mm: an STL has its own thickness; leave it out")
    units = b.get("units")
    if units not in (None, "mm", "in"):
        raise ValueError("units: 'mm' or 'in' (an STL, and some DXFs, have no units; read as mm unless you say 'in')")
    if units is not None and kind == "svg":
        raise ValueError("units: only for an STL or a DXF that does not say its own (an SVG has its size)")
    return {"kind": "import", "format": kind, "name": name, "data_b64": data,
            "thickness": float(th) if th is not None else None, "units": units,
            "artwork": b.get("artwork") is True and kind != "stl"}


def handle_get(relay: PageRelay, h, path: str, q: dict, agent: str | None) -> bool:
    if path == "/api/page/work":
        if agent:
            h._json(403, {"error": PAGE_ONLY, "human_only": True})
        else:
            h._json(200, {"work": relay.take(float(q.get("wait", 20)))})
        return True
    return False


def handle_post(relay: PageRelay, h, path: str, body, agent: str | None) -> bool:
    b = body if isinstance(body, dict) else {}
    if path == "/api/page/import":
        try:
            work = import_work(b)
        except ValueError as exc:
            h._json(400, {"error": str(exc)})
            return True
        code, out = relay.ask(work)
        h._json(code, out)
    elif path == "/api/page/result":
        if agent:
            h._json(403, {"error": PAGE_ONLY, "human_only": True})
            return True
        relay.result(str(b.get("id")), b)
        h._json(200, {"ok": True})
    else:
        return False
    return True
