"""Where Studio keeps its data: machines/, jobs/, cam-docs/, calibration/, sim-runs/, run/, the
dated session folders.

Default: the repo (tools/..), so `uv run python gserve.py` is unchanged. The desktop app
(desktop/) sets STUDIO_DATA_ROOT to ~/Library/Application Support/Studio before importing any
of the server's modules; every module that used to compute the repo root from its own file
asks here instead. Code and static files (tools/studio, tools/twin, tools/models) stay beside
the code.
"""
from __future__ import annotations

import os
from pathlib import Path

ENV = "STUDIO_DATA_ROOT"
REPO = Path(__file__).resolve().parent.parent


def data_root(default: Path = REPO) -> Path:
    v = os.environ.get(ENV, "").strip()
    return Path(v).expanduser().resolve() if v else default
