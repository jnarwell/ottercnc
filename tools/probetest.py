"""The probe routine: the three probe Learn tests (surface-map, probe-repeatability,
tool-length-sensor) driven through the controller's own probe input (Grbl G38.2 / G38.3).

It runs only where a probe is wired (service.probe_why() empty: today that is the simulator, whose
simulated controller has a simulated probe, sim.SimProbe), on the held connection under its own
policy: relative metric moves plus relative probe moves (policy.allow_probe), each step and the
excursion from the start capped (LIMITS), every move inside the homed box and watched by the
watchdog like any other. A probe move may stop short at the trip: after each one the routine reads
the [PRB:] report, waits for the machine to settle and takes the policy's offset from where the
machine really is. A probe that finds nothing (ALARM:5, or a ":0" report from G38.3) or starts on
a closed input (ALARM:4) stops the run; a failed result is never used (prior_art.probing).

Where it starts: the tool above the plate (surface-map, probe-repeatability) or above the sensor
(tool-length-sensor), no more than SEEK_MM above it. Everything is written to the run folder
(steps.jsonl as it happens, reports.txt, summary.json); the summary holds `result`, the analysis's
input (learn.analyses.surface_map / probe_repeatability / tool_length_sensor).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from policy import Limits, Policy
from prior_art import heightmap, probing
from program import Prompt
from service import MachineService, move_line, probe_why, snap

SEEK_MM = 20.0  # the first touch looks this far down (two-stage: fast seek, back off, slow touch)
FAST, SLOW, TRAVEL = 150.0, 25.0, 1000.0  # mm/min
BACKOFF_MM = 1.0
CLEAR_MM = 5.0  # above the touch between touches that move sideways
TOUCHES = 10  # probe-repeatability: prior_art.probing.probe_plan, 10 two-stage touches
REPEATS = 5  # tool-length-sensor: touches per tool
TOOL_CHANGE_RAISE_MM = 25.0  # room under the collet for a longer tool before the change
MAP_SPAN = (200.0, 150.0)  # surface-map: the grid around the start, X by Y (mm), inside the plate
MAP_SPACING = 50.0
MAP_HOP_MM = 2.0
MAP_DEPTH_MM = 12.0  # G38.3 down at most this from the hop height (the first node from the start)
LIMITS = Limits(max_step_mm=SEEK_MM + 1.0, max_excursion_mm=300.0, max_feed=TRAVEL, axes=frozenset("XYZ"))
CHUNK_MM = 10.0  # travel moves go out in pieces no longer than this


class ProbeAbort(RuntimeError):
    pass


@dataclass
class ProbeRun:
    svc: MachineService
    out_root: Path
    test_id: str
    ask: Callable[[Prompt], float | None] = lambda p: None
    plan: dict = field(default_factory=dict)
    state: dict = field(default_factory=lambda: {"running": False, "msg": "", "frac": 0.0})
    folder: Path | None = None

    # ---- plumbing
    def _say(self, msg: str, frac: float | None = None) -> None:
        self.state["msg"] = msg
        if frac is not None:
            self.state["frac"] = frac
        self.svc.note(f"probe: {msg}")

    def _row(self, kind: str, **kw) -> None:
        r = {"t": round(time.time(), 3), "kind": kind, **kw}
        self.rows.append(r)
        if self.folder is not None:
            with (self.folder / "steps.jsonl").open("a") as fh:
                fh.write(json.dumps(r, default=float) + "\n")

    def _mpos(self) -> tuple[float, float, float]:
        return tuple(self.link.wait_idle().mpos)

    def _resync(self) -> tuple[float, float, float]:
        """After a probe move (which may stop short): settle, then the policy's offset is where the
        machine really is relative to the start."""
        p = self._mpos()
        self.link.policy.offset = {a: round(p[i] - self.start[i], 4) for i, a in enumerate("XYZ")}
        return p

    def _move(self, axis: str, d: float, feed: float = TRAVEL) -> None:
        d = snap(axis, d)
        while d != 0:
            part = snap(axis, max(-CHUNK_MM, min(CHUNK_MM, d)))
            self.link.send(move_line(axis, part, feed))
            self.link.wait_idle(timeout=60.0)  # a relative move starts only from a settled position
            d = snap(axis, d - part)

    def _goto(self, axis: str, target: float, feed: float = TRAVEL) -> None:
        i = "XYZ".index(axis)
        self._move(axis, target - self._mpos()[i], feed)

    def _probe_line(self, line: str) -> str:
        """Send one probe move; return its [PRB:] report. ALARM:4/5 or no report stops the run."""
        n0 = len(self.link.messages)
        try:
            self.link.send(line, timeout=120.0)
        finally:
            new = self.link.messages[n0:]
        alarm = next((m for m in new if m.startswith("ALARM:")), None) or self.link.alarm
        rep = next((m for m in reversed(new) if m.startswith("[PRB:")), None)
        self._row("probe", line=line, report=rep, alarm=alarm)
        if alarm:
            why = {"ALARM:4": "the probe input was already closed before the move (is the clip touching the plate?)",
                   "ALARM:5": "the probe found nothing within the move"}.get(alarm, alarm)
            raise ProbeAbort(f"{why} ({alarm}); unlock and check the probe, the plate and the clip")
        if rep is None:
            raise ProbeAbort(f"no probe report for {line!r}")
        self._resync()
        return rep

    def touch(self, seek_mm: float = SEEK_MM) -> float:
        """Two-stage touch down on Z (prior_art.probing.probe_plan): a fast seek of at most seek_mm,
        in pieces of at most SEEK_MM (G38.3 for all but the last, so a longer seek is still one bound),
        back off, a slow touch; returns the tool's machine Z at the slow touch's trip and ends
        BACKOFF_MM above it."""
        lines = probing.probe_plan("Z", -1, min(seek_mm, SEEK_MM), fast=FAST, slow=SLOW, backoff_mm=BACKOFF_MM)
        left, hit = seek_mm, False
        while left > 1e-9 and not hit:
            part = min(left, SEEK_MM)
            last = left - part <= 1e-9
            ln = f"G91 G21 G94 G38.{2 if last else 3} Z{-part:.3f} F{FAST:g}"
            hit = probing.parse_report(self._probe_line(ln)).ok
            left -= part
        if not hit:
            raise ProbeAbort(f"the probe found nothing within {seek_mm:g} mm")
        rep = None
        for ln in lines[1:]:
            if "G38" in ln:
                rep = self._probe_line(ln)
                if not probing.parse_report(rep).ok:
                    raise ProbeAbort(f"the slow touch found nothing ({rep})")
            else:
                self.link.send(ln)
                self._resync()  # waits for the back-off to settle
        z = self.svc.probe("Z", -1, rep)
        self.reports.append(rep)
        return z

    # ---- the tests
    def _repeatability(self) -> dict:
        n = int(self.plan.get("touches", TOUCHES))
        zs = []
        for k in range(n):
            self._say(f"touch {k + 1} of {n} on the plate", 0.05 + 0.9 * k / n)
            zs.append(self.touch(SEEK_MM if k == 0 else BACKOFF_MM + 2.0))
            self._row("touch", n=k + 1, z=zs[-1])
        self._goto("Z", self.start[2])
        return {"plate_z": [round(z, 4) for z in zs]}

    def _tool_length(self) -> dict:
        n = int(self.plan.get("repeats", REPEATS))
        ref, new = [], []
        for k in range(n):
            self._say(f"tool 102: touch {k + 1} of {n} on the sensor", 0.05 + 0.4 * k / n)
            ref.append(self.touch(SEEK_MM if k == 0 else BACKOFF_MM + 2.0))
            self._row("touch", tool="ref", n=k + 1, z=ref[-1])
        top = self.start[2] + TOOL_CHANGE_RAISE_MM
        self._say("raising Z for the tool change", 0.48)
        self._goto("Z", top)
        diff = self.ask(Prompt("Change to tool 201 (switch the router off first). Measure with calipers how much further "
                               "tool 201 sticks out of the collet than tool 102 did, and type it (longer = positive).",
                               field="length_diff_mm", unit="mm", lo=-40.0, hi=40.0))
        if diff is None or not -40.0 <= float(diff) <= 40.0:
            raise ProbeAbort(f"length difference {diff!r} mm: type what the calipers read, -40 to 40 mm")
        self._row("tool change", length_diff_mm=diff)
        for k in range(n):
            self._say(f"tool 201: touch {k + 1} of {n} on the sensor", 0.5 + 0.45 * k / n)
            new.append(self.touch(TOOL_CHANGE_RAISE_MM + SEEK_MM if k == 0 else BACKOFF_MM + 2.0))
            self._row("touch", tool="new", n=k + 1, z=new[-1])
        self._goto("Z", top)
        return {"ref_z": [round(z, 4) for z in ref], "new_z": [round(z, 4) for z in new],
                "length_diff_mm": float(diff)}

    def _surface_map(self) -> dict:
        x, y, z0 = self.start
        w, h = self.plan.get("span", MAP_SPAN)
        grid = heightmap.plan_grid(x - w / 2, y - h / 2, x + w / 2, y + h / 2, float(self.plan.get("spacing", MAP_SPACING)))
        steps = heightmap.probe_plan(grid, clear_z=z0, depth_mm=MAP_DEPTH_MM, seek_feed=FAST, travel_feed=TRAVEL,
                                     hop_mm=MAP_HOP_MM)
        reports, highest, done, nodes = [], None, 0, grid.nx * grid.ny
        for s in steps:
            if s["kind"] == "move":
                for a in "XYZ":
                    if a.lower() in s:
                        self._goto(a, s[a.lower()])
            elif s["kind"] == "probe":
                self._say(f"point {done + 1} of {nodes}", 0.05 + 0.9 * done / nodes)
                rep = self._probe_line(s["line"])
                t = probing.parse_report(rep)
                if not t.ok:
                    raise ProbeAbort(f"point {done + 1}: the probe found no surface within {MAP_DEPTH_MM:g} mm ({rep})")
                reports.append(rep)
                highest = t.z if highest is None else max(highest, t.z)
                done += 1
            elif s["kind"] == "hop":
                self._goto("Z", min(highest + s["above_highest_mm"], self.box_top))
        self.reports = list(reports)
        hm = heightmap.from_reports(grid, reports, source=f"probe {self.folder.name if self.folder else ''}".strip())
        if self.folder is not None:
            hm.save(self.folder / "heightmap.json")
        return {"map": json.loads(hm.to_json())}

    # ---- run
    def run(self) -> dict:
        svc = self.svc
        why = probe_why()
        if why:
            return {"ok": False, "error": why}
        svc._begin("probe test")
        self.state.update(running=True, msg="starting", frac=0.0)
        folder = self.folder = self.out_root / time.strftime(f"%H%M%S-probe-{self.test_id}")
        folder.mkdir(parents=True, exist_ok=True)
        self.rows, self.reports, self.link = [], [], None
        summary: dict = {"test": self.test_id, "plan": self.plan, "seek_mm": SEEK_MM, "fast": FAST, "slow": SLOW}
        old_policy = None
        try:
            self.link = svc._need_link()
            if svc.box is None:
                raise ProbeAbort("home first (a probe result in an un-homed frame names no place)")
            old_policy = self.link.policy
            self.link.policy = Policy(LIMITS, allow_probe=True)
            self.start = self._mpos()
            self.box_top = float(svc.box["Z"][1]) if isinstance(svc.box, dict) and "Z" in svc.box else self.start[2]
            summary["start_mpos"] = list(self.start)
            fn = {"probe-repeatability": self._repeatability, "tool-length-sensor": self._tool_length,
                  "surface-map": self._surface_map}.get(self.test_id)
            if fn is None:
                raise ProbeAbort(f"no probe routine for {self.test_id}")
            summary["result"] = fn()
            summary["ok"] = True
            self._say("done", 1.0)
        except Exception as exc:  # STOP, refusal, a failed probe: back up off the surface if we can
            summary.update(ok=False, error=str(exc))
            self._say(f"stopped: {exc}")
            try:
                if self.link is not None and not (svc.wd and svc.wd.tripped) and not self.link.alarm:
                    self._move("Z", CLEAR_MM)
            except Exception:  # noqa: BLE001 - the stop reason above is what matters
                pass
        finally:
            if self.link is not None:
                self.link.policy = svc.jog_policy if old_policy is not None else self.link.policy
            summary["reports"] = list(self.reports)
            (folder / "reports.txt").write_text("\n".join(self.reports) + ("\n" if self.reports else ""))
            (folder / "summary.json").write_text(json.dumps(summary, indent=2, default=float))
            self.state.update(running=False)
            svc._end()
        return summary
