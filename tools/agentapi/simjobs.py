"""Where posted jobs go, and what the runner lists, so a --sim server never writes the repo.

Real server: the runner lists REPO/jobs and Studio posts to REPO/jobs/<date>/<name>/.

--sim (setup()): the runner's root becomes sim-runs/jobs, a folder that holds
  - a symlink per real date folder (REPO/jobs/<date> -> listed and loadable, never written:
    the runner only reads job folders, and posts never go into a symlinked folder), and
  - real folders sim-<date>/<name>/ for what the sim server posts.
so the sim's runner lists both, with the sim's own posts marked by their "sim-" date.

Never overwrite: post_dir() picks <name>, then <name>-2, -3 ... unless overwrite=True.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
SIM_PREFIX = "sim-"
MAX_VERSIONS = 999


def setup(app, real_root: Path, sim_root: Path) -> Path:
    """Point app's runner at the sim view of the jobs (idempotent)."""
    sim_root = Path(sim_root)
    sim_root.mkdir(parents=True, exist_ok=True)
    app.jobs_real_root = Path(real_root)
    app.jobs_post_prefix = SIM_PREFIX
    app.jobs.root = sim_root
    refresh(app)
    return sim_root


def refresh(app) -> None:
    """Add a symlink for each real date folder the view does not have yet."""
    real = getattr(app, "jobs_real_root", None)
    if real is None or not Path(real).is_dir():
        return
    view = Path(app.jobs.root)
    for d in sorted(Path(real).iterdir()):
        if not d.is_dir() or d.name.startswith(SIM_PREFIX):
            continue
        link = view / d.name
        if not link.exists() and not link.is_symlink():
            try:
                os.symlink(d.resolve(), link, target_is_directory=True)
            except OSError:
                pass


def is_sim(app) -> bool:
    return getattr(app, "jobs_post_prefix", "") == SIM_PREFIX


def post_dir(app, name: str, overwrite: bool = False, today: dt.date | None = None) -> Path:
    """The folder a post named `name` writes to (not created). Raises ValueError for a bad
    name or when every version is taken."""
    if not NAME.match(name or ""):
        raise ValueError("name must be lowercase letters, digits and dashes (1-64)")
    root = Path(app.jobs.root)
    day = (today or dt.date.today()).isoformat()
    base = root / f"{getattr(app, 'jobs_post_prefix', '')}{day}"
    if base.is_symlink():
        raise ValueError(f"refusing to post into {base.name}: it is a link to the real jobs")
    cand = base / name
    if overwrite or not cand.exists():
        return cand
    for k in range(2, MAX_VERSIONS + 1):
        cand = base / f"{name}-{k}"
        if not cand.exists():
            return cand
    raise ValueError(f"{name}: {MAX_VERSIONS} versions already posted today")


def job_ids(app, out: Path) -> list[str]:
    """Runner ids (relative to its root) of the job folders under `out`."""
    root = Path(app.jobs.root)
    return sorted("/".join(p.parent.relative_to(root).parts) for p in Path(out).rglob("job.nc"))
