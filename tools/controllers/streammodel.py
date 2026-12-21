"""How fast a job really runs when the host has to feed the planner over a link with a round
trip: the planner model (planner.py) plus the streaming protocol.

  send-response (jobrun today): line i goes out when line i-1's ok comes back;
  char-counting: up to `inflight` lines in the controller's RX buffer at once.

When lines arrive slower than the machine eats blocks, the planner runs dry: each block is
planned with only the blocks already received, so the machine slows toward a stop at the
end of every short window ("planner starvation", gnea/grbl wiki Interface: why
char-counting exists; bdring/FluidNC#749/#930 are the same thing over WiFi).

Parameters measured on the Shapeoko (2026-12-19 session-111340, 3415 job lines): tx -> ok
with room in the planner: 1st percentile 6.8 ms, median 17.6 ms (the median includes waits
for a free slot). How that 6-7 ms splits between USB latency and Grbl's line parse is not
measured: `parse_s` is an assumption, kept separate so it can be fitted later.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from controllers.planner import AxisLimits, Move, Profile, plan

RTT_SHAPEOKO_S = 0.0065  # measured: min tx -> ok with planner room ~6.3 ms, p1 6.8 ms
PARSE_S_ASSUMED = 0.002  # NOT measured: part of the round trip spent parsing on the 328p


@dataclass(frozen=True)
class StreamRun:
    total_s: float
    ideal_s: float  # same moves, planner always full (the controller-limited time)
    stops: int  # extra blocks that end at standstill before the last one (stop-go when starved)
    profiles: tuple[Profile, ...]

    @property
    def slowdown(self) -> float:
        return self.total_s / self.ideal_s if self.ideal_s else 1.0


def stream_time(start: tuple[float, ...], moves: Sequence[Move], axes: Sequence[AxisLimits],
                deviation_mm: float, planner_blocks: int, rtt_s: float = RTT_SHAPEOKO_S,
                inflight: int = 1, parse_s: float = PARSE_S_ASSUMED) -> StreamRun:
    """Event model: line i is sent when a send slot is free (inflight lines outstanding),
    reaches the planner rtt/2 later (after the previous line's parse), and its ok returns
    rtt/2 after it is planned. Line i waits in the RX buffer while the planner is full.
    Block i starts when block i-1 ends and line i has arrived; it is planned with the
    blocks that have arrived by then (at most planner_blocks)."""
    n = len(moves)
    if n == 0:
        return StreamRun(0.0, 0.0, 0, ())
    half = rtt_s / 2.0
    arrive = [0.0] * n  # line i in the planner
    ok_t = [0.0] * n
    end = [0.0] * n
    profiles: list[Profile] = []
    pos = tuple(start)
    v_prev = 0.0
    # arrival times depend on block ends (planner full) and block ends on arrivals: walk
    # forward, computing arrival of line i before block i is planned.
    sent = [0.0] * n
    for i in range(n):
        if i >= inflight:
            sent[i] = max(sent[i], ok_t[i - inflight])
        elif i:
            sent[i] = sent[i - 1]
        parse_ready = arrive[i - 1] + parse_s if i else 0.0
        room = end[i - planner_blocks] if i >= planner_blocks else 0.0
        arrive[i] = max(sent[i] + half, parse_ready, room)
        ok_t[i] = arrive[i] + half
        # how far ahead line i+k can have arrived before block i starts is resolved lazily:
        # estimate the start, then count the lines known by then
        t_start = max(end[i - 1] if i else 0.0, arrive[i])
        known = 1
        j_sent = sent[i]
        j_arr = arrive[i]
        j_ok = ok_t[i]
        oks = list(ok_t[max(0, i - inflight + 1):i + 1])
        while i + known < n and known < planner_blocks:
            nxt_send = oks[-inflight] if len(oks) >= inflight else j_sent
            nxt_arr = max(nxt_send + half, j_arr + parse_s)
            if nxt_arr > t_start:
                break
            j_sent, j_arr = nxt_send, nxt_arr
            j_ok = nxt_arr + half
            oks.append(j_ok)
            known += 1
        p = plan(pos, list(moves[i:i + known]), axes, deviation_mm, lookahead=known, v_start=v_prev)
        if not p:
            end[i] = t_start
            continue
        first = p[0]
        profiles.append(first)
        end[i] = t_start + first.duration
        pos, v_prev = first.end, first.v_exit
    ideal = sum(x.duration for x in plan(start, moves, axes, deviation_mm, lookahead=planner_blocks))
    stops = sum(1 for p in profiles[:-1] if p.v_exit < 1e-9)
    ideal_stops = sum(1 for p in plan(start, moves, axes, deviation_mm, lookahead=planner_blocks)[:-1]
                      if p.v_exit < 1e-9)
    return StreamRun(end[-1], ideal, stops - ideal_stops, tuple(profiles))
