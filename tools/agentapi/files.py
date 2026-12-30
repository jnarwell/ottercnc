"""A part file for an import tool: read from this computer by path, or passed as base64.

An assistant that has to paste a file as base64 cannot do it for a real part (a 100 kB STEP file is more than
it can write), so the import tools take the path the person gave. Only the part formats are read."""
from __future__ import annotations

import base64
from pathlib import Path

MAX_BYTES = 30_000_000
STEP = (".step", ".stp")
DRAWINGS = (".svg", ".dxf", ".stl")
GCODE = (".nc", ".gcode", ".tap", ".ngc", ".cnc", ".txt")


class FileError(ValueError):
    pass


def read(path: str, kinds: tuple[str, ...]) -> tuple[str, bytes]:
    """(file name, bytes) of a part file on this computer; FileError says what to do instead."""
    p = Path(path).expanduser()
    if p.suffix.lower() not in kinds:
        raise FileError(f"{p.name}: this tool reads {', '.join(kinds)} files")
    if not p.is_absolute():
        raise FileError(f"path: give the full path of {p.name} (it starts with / or ~, or a drive letter)")
    if not p.is_file():
        raise FileError(f"there is no file at {p}: ask the person where it is")
    if p.stat().st_size > MAX_BYTES:
        raise FileError(f"{p.name} is over {MAX_BYTES // 1_000_000} MB")
    try:
        return p.name, p.read_bytes()
    except OSError as exc:
        raise FileError(f"{p.name} could not be read: {exc.strerror or exc}. The person can choose it in the Part "
                        "step instead (Choose a file)") from exc


def b64(path: str | None, data_b64: str | None, name: str | None, kinds: tuple[str, ...]) -> tuple[str, str]:
    """(name, base64) from whichever of path and data_b64 was given."""
    if bool(path) == bool(data_b64):
        raise FileError("give path (the file on this computer) or data_b64, one of them")
    if path:
        got, raw = read(path, kinds)
        return got, base64.b64encode(raw).decode()
    if not name:
        raise FileError("name: the file's name, with data_b64")
    return name, str(data_b64)
