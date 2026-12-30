"""Dry-run a real job folder on the simulator, through MachineService + JobRunner + watchdog,
exactly as the app runs it (no hardware, no serial port). Reports throughput and starvation.

    uv run python simjob.py jobs/2026-12-18/nameplate [--mode air|real] [--speed K]

--line-ms T adds T ms of serial time to every job line (measured 2026-12-18: a G53 line's
tx -> ok round trip on the real port is ~6.4 ms median). --max-lines N stops after N lines.
--portd runs it as `gserve --portd` does: JobRunner on a RemoteService over portd's socket.
--speed K runs the simulated machine K times faster than the wall clock (the host is not
sped up, so K > 1 makes starvation look worse than it is; use K = 1 to measure it).
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from jobrun import JobRunner
from service import MachineService
from simgrbl import PLANNER_BLOCKS, SimGrbl


def scaled_clock(k: float):
    t0 = time.monotonic()
    return lambda: t0 + (time.monotonic() - t0) * k


@dataclass
class Meter:
    lines: int = 0
    starved: int = 0  # a job line arrived with the planner empty (machine stood waiting)
    idle_s: float = 0.0  # machine time spent standing between blocks, waiting for the host
    depth: list[int] = field(default_factory=list)  # planner blocks queued when each line arrived
    first_t: float | None = None
    last_end: float = 0.0


class MeteredSim(SimGrbl):
    """SimGrbl that records, for every job line, how full its planner was when it came in."""

    def __init__(self, *a, line_s: float = 0.0, **kw) -> None:
        super().__init__(*a, **kw)
        self.meter = Meter()
        self.line_s = line_s  # serial time per job line (44 bytes at 115200 + Grbl parse)

    def write(self, data: bytes) -> None:
        if self.line_s and data.startswith(b"G53"):
            time.sleep(self.line_s)  # the sender's write blocks while the bytes go out
        super().write(data)

    def _queue(self, line: str, jog: bool) -> None:
        if line.startswith("G53"):
            m, now = self.meter, self.clock()
            self._advance()
            m.lines += 1
            m.depth.append(self.planned())
            if m.first_t is None:
                m.first_t = now
            elif not self.blocks and self.hold_since is None:
                m.starved += 1
                m.idle_s += max(0.0, now - m.last_end)
        super()._queue(line, jog)
        if line.startswith("G53"):
            self.meter.last_end = self.blocks[-1].t_end


def home_and_zero(svc: MachineService, zero: dict) -> None:
    svc.connect()
    svc.unlock()
    svc.home()
    svc.set_work_zero_at("XYZ", tuple(zero[a] for a in "XYZ"))


def run(job_dir: Path, mode: str = "air", speed: float = 1.0, zero: dict | None = None,
        timeout_s: float | None = None, on_tick=None, period: float = 0.1,
        line_ms: float = 0.0, max_lines: int | None = None, via_portd: bool = False,
        comp: bool | None = None, trace: bool = False) -> dict:
    """One job, start to finish, on a fresh simulated machine. Returns the measurements."""
    job_dir = job_dir.resolve()
    root = job_dir.parent.parent
    job_id = f"{job_dir.parent.name}/{job_dir.name}"
    clock = scaled_clock(speed)
    sims: list[MeteredSim] = []

    def factory():
        sims.append(MeteredSim(banner=False, clock=clock, line_s=line_ms / 1000.0))
        if trace:
            sims[-1].trace = []
        return sims[-1]
    with tempfile.TemporaryDirectory() as tmp:
        svc = MachineService(factory, Path(tmp), watchdog_period=period)
        pd = None
        if via_portd:  # the app as `gserve --portd` runs it: every call over portd's socket
            from portd import PortD
            from portd_client import RemoteService
            sockdir = Path(tempfile.mkdtemp(prefix="sj"))  # AF_UNIX paths are short
            pd = PortD(svc, sockdir / "portd.sock", label="simjob").start()
            svc = RemoteService(sockdir / "portd.sock")
        try:
            home_and_zero(svc, zero or {"X": -500.0, "Y": -250.0, "Z": -60.0})
            r = JobRunner(svc, root)
            r.load(job_id)
            est = r.check_summary()[mode]["est_s"]
            t0, c0 = time.monotonic(), clock()
            r.start(mode, confirm=True, comp=comp)
            limit = timeout_s or max(120.0, 4 * est / speed)
            pauses: list[str] = []
            while r.running() and time.monotonic() - t0 < limit and (
                    max_lines is None or (r.prog.get("n") or 0) < max_lines):
                # an M0 (router dial, tool change) waits for a person's Continue; nobody is at a simulated machine
                if r.prog.get("state") == "paused" and not r._continue.is_set():
                    pauses.append(str(r.prog.get("pause")))
                    r.continue_()
                if on_tick:
                    on_tick(r, svc, sims[0])
                time.sleep(0.05)
            if r.running():
                r.abort("simjob: timeout")
                time.sleep(1.0)
            wall, sim_s = time.monotonic() - t0, clock() - c0
            m = sims[0].meter
            meta = json.loads((job_dir / "job.json").read_text()) if (job_dir / "job.json").is_file() else {}
            depth = sorted(m.depth)
            return {
                "job": job_id, "mode": mode, "speed": speed,
                "state": r.prog.get("state"), "error": r.prog.get("error"),
                "tripped": svc.wd.tripped if svc.wd else None,
                "sent": r.prog.get("n"), "N": r.prog.get("N"),
                "pauses": pauses,  # where a real run stops and waits for the person
                "wall_s": round(wall, 1), "sim_s": round(sim_s, 1),
                "lines_per_s_wall": round((r.prog.get("n") or 0) / wall, 1),
                "est_s_runner": round(est), "cycle_min_job": meta.get("cycle_min"),
                "ratio_sim_vs_cycle_min": round(sim_s / 60.0 / meta["cycle_min"], 2) if meta.get("cycle_min") else None,
                "ratio_sim_vs_runner_est": round(sim_s / est, 2) if est else None,
                "starved_lines": m.starved, "starved_idle_s": round(m.idle_s, 2),
                "planner_depth_median": depth[len(depth) // 2] if depth else None,
                "planner_depth_p05": depth[len(depth) // 20] if depth else None,
                "planner_full_frac": round(sum(1 for d in depth if d >= PLANNER_BLOCKS) / max(1, len(depth)), 3),
                "non_job_lines": [x for x in sims[0].received
                                  if len(x) > 1 and not x.startswith(("G53 G21 G1 ", "G53 G21 G94 G1 ", "$H", "$X")) and x not in ("$$", "$G")],  # $$ / $G: read at connect,
                "comp": r.prog.get("comp"),
                **({"trace": list(sims[0].trace), "targets": r.run_targets, "cmds": r.run_cmds,
                    "srcs": r.run_srcs}
                   if trace else {}),
            }
        finally:
            if pd is not None:
                svc.close()
                pd.close(disconnect=True)
            elif svc.link:
                svc.disconnect()


def main(argv: list[str]) -> None:
    job = Path(argv[0])
    mode = argv[argv.index("--mode") + 1] if "--mode" in argv else "air"
    speed = float(argv[argv.index("--speed") + 1]) if "--speed" in argv else 1.0
    line_ms = float(argv[argv.index("--line-ms") + 1]) if "--line-ms" in argv else 0.0
    max_lines = int(argv[argv.index("--max-lines") + 1]) if "--max-lines" in argv else None
    print(json.dumps(run(job, mode, speed, line_ms=line_ms, max_lines=max_lines,
                         via_portd="--portd" in argv), indent=1), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
