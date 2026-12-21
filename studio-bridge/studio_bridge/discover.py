"""Finding LinuxCNC on this computer: the module, whether it runs, which INI, which version.

Version sources, in order (each answer records where it came from):
  1. `linuxcnc.version` on the module, when the build provides it;
  2. `linuxcnc_var LINUXCNCVERSION` (a helper script installed with LinuxCNC);
  3. the Debian package version (`dpkg-query`, packages linuxcnc-uspace / linuxcnc);
Series: "2.8", "2.9", "2.10" (master in 2026 reports 2.10.0~pre). 2.8 on the Debian 10 ISO runs
Python 2.7, which this bridge (Python 3.9+) cannot import: doctor says so.

INI path, in order: stat.ini_filename (LinuxCNC running), a `-ini <path>` argument of a running
milltask/linuxcnc process (/proc), then the path given with --ini.
"""
from __future__ import annotations

import glob
import importlib
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional


def load_module(fake_ini: Optional[str] = None, **fake_kw: Any) -> Any:
    if fake_ini:
        from .fake_linuxcnc import make
        return make(fake_ini, **fake_kw)
    return importlib.import_module("linuxcnc")


def _run(cmd: List[str], timeout: float = 3.0) -> Optional[str]:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else None


def series(version: Optional[str]) -> Optional[str]:
    m = re.match(r"(\d+)\.(\d+)", version or "")
    return f"{m.group(1)}.{m.group(2)}" if m else None


def linuxcnc_version(module: Any = None, run=_run) -> Dict[str, Any]:
    v = getattr(module, "version", None) if module is not None else None
    if isinstance(v, str) and v:
        return {"version": v, "series": series(v), "source": "linuxcnc.version"}
    v = run(["linuxcnc_var", "LINUXCNCVERSION"])
    if v:
        return {"version": v, "series": series(v), "source": "linuxcnc_var"}
    for pkg in ("linuxcnc-uspace", "linuxcnc"):
        v = run(["dpkg-query", "-W", "-f=${Version}", pkg])
        if v:
            return {"version": v, "series": series(v), "source": f"dpkg {pkg}"}
    return {"version": None, "series": None, "source": "not found"}


def ini_from_proc(proc_root: str = "/proc") -> Optional[str]:
    for path in glob.glob(os.path.join(proc_root, "[0-9]*", "cmdline")):
        try:
            with open(path, "rb") as f:
                args = [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
        except OSError:
            continue
        if not args or not any(x in os.path.basename(args[0]) for x in ("milltask", "linuxcnc", "rs274")):
            continue
        for i, a in enumerate(args[:-1]):
            if a == "-ini" and args[i + 1].endswith(".ini"):
                return args[i + 1]
        for a in args[1:]:
            if a.endswith(".ini") and os.path.exists(a):
                return a
    return None


def python_info() -> Dict[str, Any]:
    return {"version": ".".join(map(str, sys.version_info[:3])), "ok": sys.version_info >= (3, 9),
            "executable": sys.executable}
