"""Recorded jobs from the real machine, as ground truth for time models.

Every session folder (`<date>/session-*/serial-raw.jsonl`) holds every byte sent to and read
from the controller with a wall-clock timestamp. The job runner writes notes:

    JOB REAL start: 2026-12-19/testpart-A1-nocomp, 3415 lines
    JOB REAL done in 324 s

Between them sit the exact `G53 G21 G1 ...` lines the machine ran (machine coordinates,
lost-motion take-ups included) and the status reports. `extract()` turns one log into `Run`s:
the lines, where the machine stood before the first line, and the measured motion time
(first job line written -> first Idle status after the last line was acknowledged), with the
things that make a run unusable for timing flagged (feed-override changes, feed holds, resets,
M0 pauses, aborts).

`build_fixture()` writes a compact gzip JSON of every clean run so the tests do not depend on
the raw captures (they stay out of git). Usage:

    uv run python -m motion.recorded ../../shapeoko-characterization   # rebuild the fixture
"""
from __future__ import annotations

import gzip
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

FIXTURE = Path(__file__).parent / "fixtures" / "recorded_jobs.json.gz"
START = re.compile(r"^JOB (REAL|AIR) start: (\S+?),(?: lost-motion comp (.*?),)? (\d+) lines")
DONE = re.compile(r"^JOB (REAL|AIR) done in (\d+) s")
STOPPED = re.compile(r"^JOB (stopped|paused)")
MPOS = re.compile(r"MPos:(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)")
OVR = re.compile(r"\|Ov:(\d+),")


@dataclass
class Run:
    job: str
    mode: str  # "REAL" | "AIR"
    comp: str  # "" or e.g. "X 0.125"
    lines: list[str]
    start_mpos: tuple[float, float, float] | None
    t_first_tx: float
    t_idle: float | None  # first Idle status after the last line's ok
    note_s: int | None  # the runner's own "done in N s"
    flags: list[str] = field(default_factory=list)

    @property
    def motion_s(self) -> float | None:
        return None if self.t_idle is None else self.t_idle - self.t_first_tx

    @property
    def clean(self) -> bool:
        return not self.flags and self.motion_s is not None


def _rows(path: Path):
    with open(path) as fh:
        for line in fh:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def extract(path: Path) -> list[Run]:
    """All job runs in one serial-raw.jsonl."""
    runs: list[Run] = []
    cur: Run | None = None
    last_mpos = None
    ovr = 100
    awaiting_ok = 0
    last_ok_t = None
    for r in _rows(path):
        d, data, t = r.get("dir"), str(r.get("data", "")), float(r.get("t", 0.0))
        if d == "rx" and data.startswith("<"):
            m = MPOS.search(data)
            if m:
                last_mpos = tuple(float(v) for v in m.groups())
            o = OVR.search(data)
            if o:
                ovr = int(o.group(1))
            if cur is not None and cur.t_idle is None and awaiting_ok == 0 and last_ok_t is not None \
                    and data.startswith("<Idle") and t > last_ok_t:
                cur.t_idle = t
            continue
        if d == "note":
            m = START.match(data)
            if m:
                cur = Run(m.group(2), m.group(1), m.group(3) or "", [], last_mpos, 0.0, None, None)
                if ovr != 100:
                    cur.flags.append(f"override {ovr}% at start")
                awaiting_ok, last_ok_t = 0, None
                runs.append(cur)
                continue
            if cur is None:
                continue
            m = DONE.match(data)
            if m:
                cur.note_s = int(m.group(2))
                cur = None
                continue
            if STOPPED.match(data) or data.startswith("STOP"):
                cur.flags.append(data[:60])
            continue
        if cur is None:
            continue
        if d == "tx" and data.startswith("G53"):
            if not cur.lines:
                cur.t_first_tx = t
            cur.lines.append(data)
            awaiting_ok += 1
            cur.t_idle = None
        elif d == "rx" and (data == "ok" or data.startswith("error")):
            if data.startswith("error"):
                cur.flags.append(f"controller {data}")
            awaiting_ok = max(0, awaiting_ok - 1)
            last_ok_t = t
        elif d == "tx_rt" and data not in ("?", "feed_100"):
            cur.flags.append(f"realtime {data}")
        elif d == "tx" and data.strip() and not data.startswith("G53"):
            cur.flags.append(f"non-job line {data[:30]}")
    return [r for r in runs if r.lines]


def sessions(root: Path) -> list[Path]:
    return sorted(Path(root).glob("2026-12-1*/session-*/serial-raw.jsonl"))


def build_fixture(root: Path, out: Path = FIXTURE) -> list[dict]:
    rows = []
    for p in sessions(root):
        for r in extract(p):
            d = asdict(r)
            d["motion_s"] = r.motion_s
            d["session"] = str(p.parent.relative_to(root))
            rows.append(d)
    out.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out, "wt") as fh:
        json.dump(rows, fh)
    return rows


def load_fixture(path: Path = FIXTURE, clean_only: bool = True) -> list[dict]:
    with gzip.open(path, "rt") as fh:
        rows = json.load(fh)
    return [r for r in rows if not clean_only or (not r["flags"] and r["motion_s"] is not None)]


if __name__ == "__main__":
    rows = build_fixture(Path(sys.argv[1]))
    for r in rows:
        print(f"{r['job']:38s} {r['mode']:4s} {r['comp']:8s} lines {len(r['lines']):6d} "
              f"motion {r['motion_s'] or 0:8.1f} s note {r['note_s']} {r['flags'][:2]}")
