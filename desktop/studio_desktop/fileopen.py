"""Files opened from Finder (double-click, drag onto the Dock icon, File > Open): what each is
and where it goes. Pure functions, so they are tested without a window.

  .svg .dxf                      Design workspace: imported as sketch shapes (design.js importText)
  .nc .gcode .ngc .tap           Control workspace: copied into the jobs folder as a job, then loaded
  .studio  (.studio.json)        a Studio CAM document: opened as the current document
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 20_000_000
DESIGN_EXT = (".svg", ".dxf")
GCODE_EXT = (".nc", ".gcode", ".ngc", ".tap")
DOC_EXT = (".studio",)
ALL_EXT = DESIGN_EXT + GCODE_EXT + DOC_EXT + (".json",)
IMPORTED_DFM = ("imported G-code {name}: NOT CHECKED (no CAM source; air cut and simulation only "
                "until it is re-posted from Manufacture)\n")


class OpenRefused(ValueError):
    pass


@dataclass(frozen=True)
class Opened:
    kind: str  # "design" | "doc" | "job"
    name: str
    text: str = ""
    job_id: str = ""


def kind_of(path: Path) -> str | None:
    n = path.name.lower()
    if n.endswith(".studio.json") or n.endswith(DOC_EXT):
        return "doc"
    if n.endswith(DESIGN_EXT):
        return "design"
    if n.endswith(GCODE_EXT):
        return "job"
    return None


def _read(path: Path) -> str:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise OpenRefused(f"{path.name}: cannot read ({exc.strerror})") from exc
    if size > MAX_BYTES:
        raise OpenRefused(f"{path.name}: {size / 1e6:.0f} MB is over the {MAX_BYTES // 1_000_000} MB limit")
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise OpenRefused(f"{path.name}: cannot read ({exc.strerror})") from exc


def job_slug(name: str) -> str:
    stem = name.rsplit(".", 1)[0].lower()
    s = re.sub(r"[^a-z0-9-]+", "-", stem).strip("-")[:56]
    return s or "imported"


def _job_folder(jobs_root: Path, prefix: str, name: str, today: dt.date) -> Path:
    base = jobs_root / f"{prefix}{today.isoformat()}"
    if base.is_symlink():
        raise OpenRefused(f"refusing to write into {base.name}: it links to the real jobs")
    slug = job_slug(name)
    for k in range(1, 1000):
        cand = base / (slug if k == 1 else f"{slug}-{k}")
        if not cand.exists():
            return cand
    raise OpenRefused(f"{slug}: too many copies today")


def import_gcode(path: Path, jobs_root: Path, prefix: str = "", today: dt.date | None = None) -> str:
    """Copy a G-code file in as a job folder; returns the runner's job id (date/name)."""
    text = _read(path)
    if not text.strip():
        raise OpenRefused(f"{path.name}: empty file")
    d = _job_folder(Path(jobs_root), prefix, path.name, today or dt.date.today())
    d.mkdir(parents=True)
    (d / "job.nc").write_text(text)
    (d / "dfm.txt").write_text(IMPORTED_DFM.format(name=path.name))
    (d / "job.json").write_text(json.dumps({"source": str(path), "imported": dt.datetime.now().isoformat(
        timespec="seconds"), "dfm_ok": False}, indent=1))
    return "/".join(d.relative_to(jobs_root).parts)


def open_path(path: Path, jobs_root: Path, prefix: str = "") -> Opened:
    path = Path(path)
    k = kind_of(path)
    if k is None:
        raise OpenRefused(f"{path.name}: Studio opens .svg, .dxf, .nc, .gcode and .studio files")
    if k == "job":
        return Opened("job", path.name, job_id=import_gcode(path, jobs_root, prefix))
    text = _read(path)
    if k == "doc":
        try:
            doc = json.loads(text)
        except ValueError as exc:
            raise OpenRefused(f"{path.name}: not a Studio document (bad JSON: {exc})") from exc
        if isinstance(doc, dict) and isinstance(doc.get("doc"), dict):  # a server envelope
            doc = doc["doc"]
        if not isinstance(doc, dict) or not isinstance(doc.get("setups"), list):
            raise OpenRefused(f"{path.name}: not a Studio document (no setups)")
        return Opened("doc", path.name, text=json.dumps(doc))
    return Opened("design", path.name, text=text)
