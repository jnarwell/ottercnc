"""Version, build and the About box text."""
from __future__ import annotations

import json
from pathlib import Path

from . import paths

VERSION_FILE = "version.json"  # written by build.sh: {"version", "build", "commit", "built"}

THIRD_PARTY = ("Includes Python (PSF-2.0), PyObjC (MIT), NumPy (BSD-3-Clause), OpenCV (Apache-2.0), "
               "Shapely and GEOS (BSD-3-Clause, LGPL-2.1), pyserial (BSD-3-Clause), sounddevice and "
               "PortAudio (MIT), fontTools (MIT), svgelements (MIT), MCP SDK (MIT), pydantic (MIT), "
               "three.js (MIT) and the PyInstaller bootloader (GPL-2.0 with its exception).\n\n"
               # CC BY-SA asks for the credit, the licence and that changes were made (release/legal/LICENSING.md)
               "The 3D models of the LongMill MK2 and AltMill (Sienci Labs) and the original X-Carve "
               "(Inventables) are adapted, with changes, from their makers' published designs, "
               "CC BY-SA 4.0 (creativecommons.org/licenses/by-sa/4.0). The makers do not endorse OtterCNC.")
COPYRIGHT = "Jamie Marwell and contributors. GPL-3.0-or-later (app), Apache-2.0 (formats, adapters, agent API)."


def version_info() -> dict:
    p = paths.code_dir() / VERSION_FILE if paths.frozen() else paths.DESKTOP / "build" / VERSION_FILE
    try:
        v = json.loads(Path(p).read_text())
        if isinstance(v, dict):
            return v
    except (OSError, ValueError):
        pass
    return {"version": "0.1.0-dev", "commit": "source", "built": ""}


def build_text(v: dict | None = None) -> str:
    """'build 16 (637431d)': the running build, as the release feed numbers it."""
    v = version_info() if v is None else v
    b = str(v.get("build") or "").strip()
    return f"build {b} ({v.get('commit')})" if b else str(v.get("commit"))


def about_box_version(v: dict | None = None) -> str:
    """'build 16, 637431d': the macOS About panel puts this in parentheses after the version
    itself, so it carries none of its own (it read "0.1.0 (build 17 (2f581e7))")."""
    v = version_info() if v is None else v
    b = str(v.get("build") or "").strip()
    return f"build {b}, {v.get('commit')}" if b else str(v.get("commit"))


def version_text(v: dict | None = None) -> str:
    v = version_info() if v is None else v
    return f"Version {v.get('version')}, {build_text(v)}"


def about_lines(machine_label: str) -> str:
    v = version_info()
    built = f"Built {v['built']}. " if v.get("built") else ""
    return f"{version_text(v)}\n{built}Machine: {machine_label}\n\n{COPYRIGHT}\n\n{THIRD_PARTY}\n"
