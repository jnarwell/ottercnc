"""Stop records: every STOP or trip, where the machine was, what was running, and whether its
position survived (clean).

STOP itself is unchanged (grbl.GrblLink.stop_now: feed hold, wait for the deceleration to end,
soft reset). A reset after the machine has stopped keeps Grbl's position; a reset during motion
gives ALARM:3 and loses it (gnea/grbl#413, #1176). The real Shapeoko answered a clean STOP with
the banner and Idle at the same MPos (2026-12-17 session-115539: -596.575,-191.650,-74.985 before
and after). So a stop is CLEAN only when:
  - stop_now's wait ended because the hold finished (Hold:0) or the machine was already Idle,
  - no ALARM line arrived after the stop began, and no limit alarm is in force,
  - the controller answered after the reset, not in Alarm, at the position it reported before.
Anything else, or anything not known (no answer within SETTLE_S), is not clean.

What happens after a stop follows from it (Jamie, 2026-12-23: "capture place and carry it
forward"): clean keeps homing and work zero and offers "Resume from here"; not clean asks for
Home, then Restore work zero, then offers the same resume.

Records are JSON lines: one file per run day (the run log's folder) and one per job (its folder),
so they stay with the job and become data. The person's "What happened?" text is added to both.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

SETTLE_S = 2.0  # longest wait for the controller to answer after the reset
# MPos before and after the reset must agree within one motor step (X/Y 0.025 mm, Z 0.005). Grbl reports
# whole steps, so on the controller they agree exactly; the simulator reports the position between
# steps while it moves and snaps it to a step at the reset (simgrbl._stop_here).
POS_TOL_MM = 0.026
REASON_MAX = 2000  # characters of the person's own words kept

CLEAN_OUTCOMES = ("decelerated", "idle")
OUTCOME_WHY = {
    "timeout": "it was still slowing down when the controller was reset",
    "silent": "the controller did not answer, so it was reset at once",
    "critical": "a limit alarm had already stopped it",
    "alarm": "the controller was already in alarm",
    "restarted": "the controller had restarted by itself, so its position means nothing",
}
_LOCK = threading.Lock()


def settle(link, ev: dict, settle_s: float = SETTLE_S, ask=True) -> dict | None:
    """The controller's first status after the reset (asking for it, since the watchdog that polled
    has stopped), or None if it does not answer within settle_s."""
    end = time.time() + settle_s
    t_reset = ev.get("t_reset") or ev.get("t") or 0.0
    last_ask = 0.0
    while time.time() < end:
        s = link.status
        if s is not None and s.t > t_reset + 0.02:
            return {"state": s.state, "mpos": tuple(s.mpos), "raw": s.raw}
        if ask and time.time() - last_ask > 0.15:
            last_ask = time.time()
            try:
                link.realtime("?")
            except Exception:  # port gone: no answer is coming
                return None
        time.sleep(0.02)
    return None


def classify(ev: dict, after: dict | None, messages_since: list[str], critical: str | None) -> tuple[bool, str]:
    """(clean, why not) from stop_now's record, the first status after the reset, the controller's
    messages since the stop began and the limit lock. Uncertain is not clean."""
    outcome = ev.get("outcome")
    if outcome not in CLEAN_OUTCOMES:
        return False, OUTCOME_WHY.get(outcome, f"the stop ended its wait as {outcome!r}")
    alarms = [m for m in messages_since if m.startswith("ALARM:")]
    if alarms:
        return False, f"the controller reported {alarms[0]}" + (" (reset while moving)" if alarms[0] == "ALARM:3" else "")
    if critical:
        return False, f"a limit alarm ({critical}) is in force"
    if after is None:
        return False, "the controller did not answer after the reset"
    if after["state"] == "Alarm":
        return False, "the controller came back in alarm"
    before = ev.get("mpos")
    if before is None:
        return False, "no position was reported before the stop"
    d = max(abs(a - b) for a, b in zip(before, after["mpos"]))
    if d > POS_TOL_MM:
        return False, f"the position changed by {d:.3f} mm across the reset"
    return True, ""


def who(reason: str) -> str:
    """Who or what stopped it, from the reason the STOP carried (gserve.stop_reason, safety trips)."""
    r = (reason or "").lower()
    if r.startswith("stop sent by"):
        return "agent"
    if "operator" in r:
        return "person"
    if "shutting down" in r or "client" in r:
        return "app closing"
    if r.startswith("program") or "aborted while moving" in r or "did not settle" in r:
        return "program"
    return "watchdog"


def _fs(raw: str | None) -> tuple[float | None, float | None]:
    """Feed (mm/min) and spindle (rpm) from a status report's FS: field."""
    if not raw or "|FS:" not in raw:
        return None, None
    try:
        a, b = raw.split("|FS:", 1)[1].split("|", 1)[0].rstrip(">").split(",")[:2]
        return float(a), float(b)
    except ValueError:
        return None, None


def build(ev: dict, reason: str, ctx: dict, clean: bool, why: str, after: dict | None) -> dict:
    """The record. ctx: what was running (filled by the app: job / test / move), work zero, extras."""
    t = ev.get("t") or time.time()
    mpos = ev.get("mpos")
    zero = ctx.get("work_zero") or {}
    wpos = None
    if mpos is not None and all(zero.get(a) is not None for a in "XYZ"):
        wpos = [round(mpos[i] - zero[a], 3) for i, a in enumerate("XYZ")]
    feed, rpm = _fs(ev.get("raw"))
    return {
        "id": f"stop-{int(t * 1000)}", "t": round(t, 3),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t)),
        "by": who(reason), "reason": reason, "control": ctx.get("control"),
        "running": ctx.get("running") or {"kind": "nothing"},
        "mpos": None if mpos is None else [round(v, 3) for v in mpos], "wpos": wpos,
        "work_zero": zero, "homed": ctx.get("homed"), "simulator": bool(ctx.get("simulator")),
        "state_before": ev.get("state"), "feed_mm_min": feed, "spindle_rpm": rpm,
        "feed_override": ctx.get("feed_override"),
        "outcome": ev.get("outcome"), "clean": bool(clean), "why_not_clean": why or None,
        "after": None if after is None else {"state": after["state"], "mpos": [round(v, 3) for v in after["mpos"]]},
        "what_happened": "",
    }


def append(path: Path, rec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, path.open("a") as f:
        f.write(json.dumps(rec) + "\n")


def read(path: Path, limit: int = 50) -> list[dict]:
    """The newest `limit` records, newest first. A torn or foreign line is skipped."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and str(r.get("id", "")).startswith("stop-"):
            out.append(r)
    return out[::-1][:limit]


def set_text(path: Path, stop_id: str, text: str) -> dict | None:
    """The person's "What happened?" on record stop_id in this file; the updated record, or None."""
    text = str(text or "").strip()[:REASON_MAX]
    with _LOCK:
        try:
            lines = path.read_text().splitlines()
        except OSError:
            return None
        found = None
        for i, ln in enumerate(lines):
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("id") == stop_id:
                r["what_happened"] = text
                r["what_happened_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                lines[i] = json.dumps(r)
                found = r
        if found is None:
            return None
        tmp = path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n")
        tmp.replace(path)
        return found


def words(rec: dict) -> str:
    """'Stopped at line 517 of 1533, X 41.20 Y 12.05 Z -0.50 in work coordinates' (or machine)."""
    run = rec.get("running") or {}
    head = "Stopped"
    if run.get("line"):
        head += f" at line {run['line']}" + (f" of {run['of_line']}" if run.get("of_line") else "")
    p, frame = (rec.get("wpos"), "work") if rec.get("wpos") else (rec.get("mpos"), "machine")
    if p:
        head += ", " + " ".join(f"{a} {v:.2f}" for a, v in zip("XYZ", p)) + f" in {frame} coordinates"
    return head
