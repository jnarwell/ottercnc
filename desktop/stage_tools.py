"""Stage the server code the app bundles: the same files and redactions as the public source
export (tools/release: ALLOWLIST, REDACTIONS, the neutral template machine model), so the app
carries nothing the public source does not. Run by studio.spec before Analysis.

  uv run python stage_tools.py OUT_DIR      -> OUT_DIR/tools/... (cleared first)

Differences from the export, on purpose:
- files come from the working tree (a local build tests what is on disk; build.sh marks +dirty);
- tests, test fixtures and the page's mock data are left out (an app needs none of them);
- the gauge reader's three template files and the plate font (cam/fonts) are added: the code
  loads them at run time;
- a redaction that no longer matches is a warning here, not a failure (the export itself fails).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

DESK = Path(__file__).resolve().parent
REPO = DESK.parent
RELEASE = REPO / "tools" / "release"
SKIP_DIRS = ("tests", "studio/test", "twin/test", "studio/mock", "__pycache__", "release")
RUNTIME_FIXTURES = ("tools/fixtures/gauge-2026-12-17.png", "tools/fixtures/gauge-glyphs.npz",
                    "tools/fixtures/gauge-arrow-up.npy")
# files the code loads at run time that the ALLOWLIST does not name yet (newer than it)
RUNTIME_EXTRA = ("tools/cam/fonts/DejaVuSans-Bold.ttf", "tools/cam/fonts/LICENSE_DEJAVU",
                 "tools/cam/fonts/otter-mark.svg")


def _export_module():
    sys.path.insert(0, str(RELEASE))
    try:
        import export  # tools/release/export.py
    finally:
        sys.path.remove(str(RELEASE))
    return export


def _skip(rel: str) -> bool:
    """rel is relative to tools/."""
    name = Path(rel).name
    if name.endswith(".py") and (name.startswith("test_") or name == "conftest.py"):
        return True  # (twin/js/test_tab.js is the page's Test tab, not a test)
    return any(rel == d or rel.startswith(d + "/") or f"/{d}/" in rel for d in SKIP_DIRS)


def selected(export) -> list[str]:
    tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "tools"], capture_output=True,
                             text=True, check=True).stdout.splitlines()
    keep, drop = export.read_allowlist(RELEASE / "ALLOWLIST")
    files = [r for r in export.select(tracked, keep, drop)
             if r.startswith("tools/") and not _skip(r[len("tools/"):]) and (REPO / r).is_file()]
    extra = {f for f in RUNTIME_FIXTURES + RUNTIME_EXTRA if (REPO / f).is_file()}
    return sorted(set(files) | extra)


def redact(export, out: Path) -> list[str]:
    warnings = []
    for r in export.REDACTIONS:
        p = out / r.path
        if not r.path.startswith("tools/") or not p.exists():
            continue
        text, n = re.subn(r.pattern, r.repl, p.read_text())
        if n != r.count:
            warnings.append(f"redaction {r.pattern!r} in {r.path}: {n} matches, export expects {r.count}")
        p.write_text(text)
    return warnings


def stage_public(out: Path) -> dict:
    """In the public source (no tools/release), the tree is already the export: take tools/ as is."""
    tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "tools"], capture_output=True,
                             text=True, check=True).stdout.splitlines()
    files = sorted({r for r in tracked if not _skip(r[len("tools/"):]) and (REPO / r).is_file()}
                   | {f for f in RUNTIME_FIXTURES + RUNTIME_EXTRA if (REPO / f).is_file()})
    for rel in files:
        dst = out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, dst)
    return {"files": len(files), "warnings": []}


def stage(out: Path) -> dict:
    if out.exists():
        shutil.rmtree(out)
    if not (RELEASE / "export.py").is_file():
        return stage_public(out)
    export = _export_module()
    files = selected(export)
    for rel in files:
        dst = out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, dst)
    warnings = redact(export, out)
    model = out / export.MODEL_PATH
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_text(json.dumps(export.template_model(json.loads((REPO / export.MODEL_PATH).read_text())),
                                indent=2) + "\n")
    return {"files": len(files), "warnings": warnings}


if __name__ == "__main__":
    r = stage(Path(sys.argv[1]).resolve())
    for w in r["warnings"]:
        print(f"stage_tools: WARNING {w}")
    print(f"stage_tools: {r['files']} files")
