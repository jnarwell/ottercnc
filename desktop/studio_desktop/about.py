"""Version and the About box text, including the licence plan (draft LICENSE files are separate
work; this is what the About box says until they exist)."""
from __future__ import annotations

import json
from pathlib import Path

from . import paths

VERSION_FILE = "version.json"  # written by build.sh: {"version", "commit", "built"}

LICENCE_PLAN = """Licences (plan, pending the LICENSE files)

OtterCNC, the application (server, UI, desktop shell): GPL-3.0-or-later.
The standard layer (machine-profile schema, intent/job spec, agent API schemas and the
MCP tool definitions): Apache-2.0, so other tools can read and write the same files.

Bundled third-party software keeps its own licence:
Python (PSF-2.0), PyObjC (MIT), NumPy (BSD-3-Clause), OpenCV (Apache-2.0),
Shapely and GEOS (BSD-3-Clause / LGPL-2.1), pyserial (BSD-3-Clause),
sounddevice and PortAudio (MIT), fontTools (MIT), svgelements (MIT), MCP SDK (MIT),
pydantic (MIT), three.js (MIT), PyInstaller bootloader (GPL-2.0 with the bootloader exception).
"""


def version_info() -> dict:
    p = paths.code_dir() / VERSION_FILE if paths.frozen() else paths.DESKTOP / "build" / VERSION_FILE
    try:
        v = json.loads(Path(p).read_text())
        if isinstance(v, dict):
            return v
    except (OSError, ValueError):
        pass
    return {"version": "0.1.0-dev", "commit": "source", "built": ""}


def about_lines(machine_label: str) -> str:
    v = version_info()
    head = (f"Version {v.get('version')} ({v.get('commit')}{', built ' + v['built'] if v.get('built') else ''})\n"
            f"Machine: {machine_label}\n\n"
            "You say what must be achieved; the software decides what the machine does.\n\n")
    return head + LICENCE_PLAN
