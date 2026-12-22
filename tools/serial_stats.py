"""Controller timing from the raw serial logs: move durations vs the planned trapezoid, reply
latency ('ok' after a line), status reply latency ('<...>' after '?').

    uv run python serial_stats.py ../2026-12-17/session-*/serial-raw.jsonl
"""
from __future__ import annotations

import json
import re
import statistics as st
import sys

from machine_model import Trapezoid, shapeoko4xl

MOVE = re.compile(r"^(?:G91 G21 (?:G94 )?G1|\$J=G91 G21)\s+([XYZ])(-?[\d.]+)\s+F([\d.]+)")


def analyse(path: str, t0: float | None = None, t1: float | None = None) -> dict:
    """t0 / t1 (wall clock): only lines sent in that window (one learn run, not the whole session).
    A burst (move lines sent back to back before the machine goes Idle, as service.Driver.path
    queues them) is timed as one entry when every line reverses the one before on the same axis:
    the machine stops at each reversal, so the planned time is the sum of the trapezoids."""
    rows = [json.loads(l) for l in open(path)]
    if t0 is not None or t1 is not None:
        lo, hi = t0 if t0 is not None else float("-inf"), t1 if t1 is not None else float("inf")
        rows = [r for r in rows if lo <= r["t"] <= hi]
    P = shapeoko4xl()
    ok_lat, st_lat, moves = [], [], []
    pend_q = None
    skip_to = -1
    for i, r in enumerate(rows):
        d, data, t = r["dir"], str(r["data"]), r["t"]
        if d == "tx_rt" and data == "?":
            pend_q = t
        elif d == "rx" and data.startswith("<") and pend_q is not None:
            st_lat.append(t - pend_q)
            pend_q = None
        elif d == "tx":
            m = MOVE.match(data)
            for r2 in rows[i + 1:i + 40]:
                if r2["dir"] == "rx" and r2["data"] in ("ok",) or str(r2["data"]).startswith("error"):
                    ok_lat.append(r2["t"] - t)
                    break
            if not m or i <= skip_to:
                continue
            axis, dist, feed = m.group(1), float(m.group(2)), float(m.group(3))
            a = P.axis(axis)
            plan = Trapezoid.plan(dist, feed, a.accel_mm_s2, a.max_rate_mm_min).duration
            # moving from the first non-Idle status after the line until the first Idle after it
            t_run = t_idle = None
            burst = [(axis, dist, plan)]
            last = i
            for j in range(i + 1, min(len(rows), i + 4000)):
                r2 = rows[j]
                s = str(r2["data"])
                if r2["dir"] == "tx":
                    m2 = MOVE.match(s)
                    if m2 is None or t_idle is not None:
                        break
                    a2 = P.axis(m2.group(1))
                    burst.append((m2.group(1), float(m2.group(2)),
                                  Trapezoid.plan(float(m2.group(2)), float(m2.group(3)), a2.accel_mm_s2,
                                                 a2.max_rate_mm_min).duration))
                    last = j
                    continue
                if r2["dir"] != "rx" or not s.startswith("<"):
                    continue
                if s.startswith("<Run") or s.startswith("<Jog"):
                    t_run = t_run or r2["t"]
                elif s.startswith("<Idle") and t_run:
                    t_idle = r2["t"]
                    break
            if not (t_run and t_idle):
                continue
            if len(burst) == 1:
                moves.append({"axis": axis, "dist": dist, "feed": feed, "planned_s": plan,
                              "seen_s": t_idle - t, "first_run_s": t_run - t})
                continue
            skip_to = last
            reverses = all(b[0] == axis and b[1] * p[1] < 0 for p, b in zip(burst, burst[1:]))
            if reverses:
                moves.append({"axis": axis, "dist": sum(abs(b[1]) for b in burst), "feed": feed,
                              "planned_s": sum(b[2] for b in burst), "seen_s": t_idle - t,
                              "first_run_s": t_run - t, "lines": len(burst)})
    return {"ok_latency": ok_lat, "status_latency": st_lat, "moves": moves}


def main(paths: list[str]) -> int:
    allm, oks, sts = [], [], []
    for p in paths:
        a = analyse(p)
        allm += a["moves"]; oks += a["ok_latency"]; sts += a["status_latency"]  # noqa: E702
    def q(xs, p):
        xs = sorted(xs)
        return xs[int(p * (len(xs) - 1))] if xs else float("nan")
    print(f"'ok' latency   n={len(oks)}  median {1000*st.median(oks):.1f} ms  p95 {1000*q(oks,.95):.1f} ms  max {1000*max(oks):.0f} ms")
    print(f"status latency n={len(sts)} median {1000*st.median(sts):.1f} ms  p95 {1000*q(sts,.95):.1f} ms  max {1000*max(sts):.0f} ms")
    big = [m for m in allm if abs(m["dist"]) >= 1.0]
    print(f"moves >= 1 mm with Run..Idle seen: {len(big)}")
    by = {}
    for m in big:
        by.setdefault((abs(m["dist"]), m["feed"]), []).append(m)
    print(" dist  feed   planned   seen(med)  extra(med)  n")
    for (d, f), ms in sorted(by.items()):
        seen = st.median(x["seen_s"] for x in ms)
        print(f" {d:5g} {f:5g}  {ms[0]['planned_s']:7.3f}s  {seen:7.3f}s  {seen - ms[0]['planned_s']:+7.3f}s  {len(ms)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
