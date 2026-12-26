"""What an action can break, in plain words, from the checks that decide whether it may run.

risks(app, action, params, detail) -> [{check, level, text, short}], level:
  stop  the action is refused now for this reason (the same check refuses it at request time)
  warn  it may run, and this is what could go wrong
  info  what it changes that a person should know

Every entry comes from a check on the live state: the homed box, the keep-out zones of this
machine (machine_rules), work zero, the alarm and the watchdog (approvals.machine_state), the loaded
program's pre-check and its gates (flowrules.cut_gates), the camera's clamp estimates (fixtures),
the setup the job's document records (which tool, clamps, zero), and the plan the preview made.
Nothing here is a fixed paragraph: an entry exists only when its check fires, and its words carry
the numbers and names the check found. The approval card and the dry run (POST
/api/approvals/preview, MCP studio_preview_action) show the same list.
"""
from __future__ import annotations

from typing import Any

MOVES = ("home", "jog", "move", "demo", "job.run", "job.resume", "job.continue", "motion.resume", "motion.feed")
NEAR_LIMIT_MM = 2.0   # a path this close to a travel end is called out
NEAR_ZONE_MM = 5.0    # a path this close to a keep-out zone is called out


def _r(level: str, check: str, text: str, short: str | None = None) -> dict:
    """short: the card's one line (the person reads it at a glance; the full text is one click away
    and is what the assistant is told)."""
    return {"check": check, "level": level, "text": text, "short": short or text}


def _zones(app) -> list:
    try:
        return list(app.svc.current_rules().keep_out)
    except Exception:  # noqa: BLE001 - unreadable rules: say so below, never guess none
        return []


def _zone_words(zones: list) -> str:
    if not zones:
        return ""
    return ", ".join(f"'{z.name}'" + (f" ({z.why})" if getattr(z, "why", "") else "") for z in zones)


def tool_words(app) -> str:
    """The cutter in the loaded program's words ('the 6.35 mm flat end mill'), else 'the tool'."""
    job = getattr(app.jobs, "job", None)
    t = (job.tool if job is not None else None) or {}
    if isinstance(t, dict) and (t.get("name") or t.get("dia")):
        name = t.get("name") or t.get("id") or "cutter"
        dia = t.get("dia")
        return f"the {dia:g} mm {name}" if isinstance(dia, (int, float)) and str(dia) not in str(name) else f"the {name}"
    return "the tool"


def linked_doc(app) -> tuple[str | None, dict | None]:
    """The job document whose written program is the loaded one: (name, doc) or (None, None)."""
    job = getattr(app.jobs, "job", None)
    if job is None:
        return None, None
    try:
        from intent import camdocs
        root = camdocs.root_for(app)
        import flowrules
        for row in camdocs.list_docs(root):
            env = camdocs.get(root, row["name"])
            d = env.get("doc") or {}
            if job.id in flowrules.programs_of(d.get("job") or {}) or ((d.get("job") or {}).get("setup") or {}).get("job_id") == job.id:
                return row["name"], d
    except Exception:  # noqa: BLE001 - no documents is a fact, not an error
        return None, None
    return None, None


def _setup_items(doc: dict | None) -> dict:
    return (((doc or {}).get("job") or {}).get("setup") or {}).get("items") or {}


def _bbox_of(detail: dict) -> tuple[list, list] | None:
    bb = (detail or {}).get("bbox")
    if isinstance(bb, dict) and "lo" in bb and "hi" in bb:
        return list(bb["lo"]), list(bb["hi"])
    a, b = (detail or {}).get("from_mpos"), (detail or {}).get("to_mpos")  # a jog step
    if a and b:
        return [min(a[i], b[i]) for i in range(3)], [max(a[i], b[i]) for i in range(3)]
    path = (detail or {}).get("path") or []
    if path:
        return [min(p[i] for p in path) for i in range(3)], [max(p[i] for p in path) for i in range(3)]
    return None


def _limits(app, lo: list, hi: list) -> list[dict]:
    box = getattr(app.svc, "box", None)
    if not box:
        return []
    out = []
    for i, a in enumerate("XYZ"):
        blo, bhi = box[a]
        m = min(lo[i] - blo, bhi - hi[i])
        if m < NEAR_LIMIT_MM:
            out.append(_r("warn", "soft_limits", f"The path comes within {max(m, 0):.1f} mm of the {a} travel limit "
                                                  f"({blo:.1f} to {bhi:.1f} mm): a small error in zero or a lost step reaches the end stop.", short=f"Path within {max(m, 0):.1f} mm of the {a} travel limit."))
    return out


def _zone_gap(z, lo: list, hi: list) -> float:
    """mm between the path's box and the zone's box (0 = they overlap); open axes are infinite."""
    return max(max(z.lo[i] - hi[i], lo[i] - z.hi[i], 0.0) for i in range(3))


def _near_zones(zones: list, lo: list, hi: list) -> list[dict]:
    out = []
    for z in zones:
        g = _zone_gap(z, lo, hi)
        if g < NEAR_ZONE_MM:
            out.append(_r("warn", "keep_out", f"The path passes within {g:.1f} mm of keep-out zone '{z.name}'"
                                              + (f" ({z.why})" if getattr(z, "why", "") else "") + ".", short=f"Path within {g:.1f} mm of keep-out zone '{z.name}'."))
    return out


def _below_stock(app, lo: list) -> list[dict]:
    wz = (getattr(app.svc, "work_zero", {}) or {}).get("Z")
    if wz is None:
        return []
    d = wz - lo[2]
    if d > 0.01:
        return [_r("warn", "stock_top", f"This goes {d:.2f} mm below the stock top (work Z0 is at MPos Z {wz:.2f}): "
                                        f"{tool_words(app)} will touch or cut into the stock.", short=f"Goes {d:.2f} mm below the stock top.")]
    return []


def _machine(app, action: str, state: dict) -> list[dict]:
    out = []
    zones = _zones(app)
    if not state.get("connected"):
        out.append(_r("stop", "connected", "The machine is not connected: connect it first (studio_connect).", short="The machine is not connected."))
        return out
    if state.get("tripped"):
        out.append(_r("stop", "watchdog", f"The watchdog stopped the machine ({state['tripped']}). Nothing moves until "
                                          f"a person re-arms it at the machine; position may be lost, so it is homed again.", short="The watchdog stopped the machine: re-arm and home first."))
    if state.get("alarm") and action not in ("home", "unlock"):
        out.append(_r("stop", "alarm", f"The controller is in alarm ({state['alarm']}): its position is not trusted. "
                                       f"Ask for unlock or home first.", short="The controller is in alarm: unlock or home first."))
    if not state.get("homed") and action in MOVES and action != "home":
        where = _zone_words(zones) or "whatever is on the bed (vise, clamps, the stock)"
        out.append(_r("stop", "homed", f"The machine is not homed: OtterCNC does not know where the travel ends are, "
                                       f"so the soft limits and the keep-out zones cannot be enforced. A move now could "
                                       f"drive {tool_words(app)} into {where} or into an end stop. Ask for 'home' first.", short="Not homed: limits and keep-out zones cannot be enforced."))
    return out


def _work_zero_missing(app) -> list[str]:
    return [a for a, v in (getattr(app.svc, "work_zero", {}) or {}).items() if v is None]


def risks(app, action: str, params: dict | None, detail: dict | None = None) -> list[dict]:
    """The consequences of `action` with `params` now. detail: the preview's detail (its planned
    path, bbox, clamp warnings), when the preview was made."""
    from .approvals import machine_state

    params = params or {}
    detail = detail or {}
    try:
        state = machine_state(app)
    except Exception:  # noqa: BLE001
        state = {}
    out: list[dict] = []
    if action in MOVES or action in ("unlock", "workzero.set", "workzero.restore"):
        out += _machine(app, action, state)
    zones = _zones(app)
    bb = _bbox_of(detail)

    if action == "home":
        wz = {a: v for a, v in (state.get("work_zero") or {}).items() if v is not None}
        try:
            corner = (app.twin.machines() or [{}])[0].get("home") or "its home switches"
        except Exception:  # noqa: BLE001
            corner = "its home switches"
        out.append(_r("info", "homing", f"Homing raises Z first, then drives X and Y to the switches at {corner}: "
                                        f"anything on the gantry's way is hit.", short="Homing drives to the switches: clear the gantry's way."))
        try:
            ck = list(app.svc.current_rules().home_checklist)
        except Exception:  # noqa: BLE001
            ck = []
        if ck:
            out.append(_r("warn", "home_checklist", "This machine's checklist before homing: " + "; ".join(ck) + ".", short=(lambda t: t if len(t) <= 80 else "This machine has a checklist before homing.")("Before homing: " + "; ".join(ck) + ".")))
        if wz:
            out.append(_r("warn", "work_zero", f"Homing clears work zero ({', '.join(f'{a} {v:.2f}' for a, v in wz.items())}) "
                                               f"and resets the air cut: set or restore the zero again after it.", short="Homing clears work zero and the air cut."))
    elif action == "unlock":
        out.append(_r("warn", "alarm", "Unlock clears the alarm without homing: the position the controller reports "
                                       "may be wrong until the machine is homed.", short="Unlock without homing: the position may be wrong."))
    elif action in ("jog", "move", "demo"):
        if bb:
            out += _limits(app, *bb) + _near_zones(zones, *bb) + _below_stock(app, bb[0])
        for w in detail.get("clamp_warnings") or []:
            out.append(_r("warn", "clamps", f"The camera estimates a clamp on the path: {w.get('text') or w}."))
    elif action == "job.run":
        out += _job_risks(app, params, detail, zones, bb)
    elif action == "job.resume":
        out += _resume_risks(app, params, detail, zones, bb)
    elif action == "job.continue":
        out.append(_r("warn", "pause", f"The program stopped at '{detail.get('pause') or 'an M0 pause'}' for a reason: "
                                       "do what it asked (change the tool, switch the router) before it goes on.", short="The program paused for a reason: do what it asked first."))
    elif action == "motion.resume":
        out.append(_r("info", "resume", "The run goes on from where it held, at the feed it had."))
    elif action == "motion.feed":
        pct, cur = detail.get("pct"), detail.get("from_pct")
        if isinstance(pct, (int, float)) and isinstance(cur, (int, float)) and pct > cur:
            out.append(_r("warn", "feed", f"Raising the feed from {cur:g}% to {pct:g}% raises the chip load on "
                                          f"{tool_words(app)} by {pct / max(cur, 1):.2f} times: a small cutter can break "
                                          f"and the finish gets worse.", short=f"Feed up to {pct:g}%: more load on the cutter."))
        elif isinstance(pct, (int, float)):
            out.append(_r("info", "feed", f"Lowering the feed to {pct:g}% makes the run take longer; nothing else changes."))
    elif action in ("workzero.set", "workzero.restore"):
        out += _zero_risks(app, action, params, detail)
    elif action == "keepout.set":
        out += _keepout_set_risks(app, detail)
    elif action == "keepout.remove":
        z = detail.get("zone") or {}
        if z:
            out.append(_r("warn", "keep_out", f"Removing keep-out zone '{z.get('name')}'"
                                              + (f" ({z.get('why')})" if z.get("why") else "")
                                              + f" lets moves and cuts enter X {z.get('x') or 'all'}, Y {z.get('y') or 'all'}, "
                                                f"Z {z.get('z') or 'all'}: whatever it protects can be hit.", short=f"Removes keep-out zone '{z.get('name')}'."))
    elif action == "haas.save":
        if detail.get("exists"):
            out.append(_r("warn", "overwrite", f"{detail.get('filename')} is already in {detail.get('folder')}: saving "
                                               f"replaces the program the machinist may already have proved out.",
                          short=f"Replaces {detail.get('filename')}."))
        out.append(_r("info", "haas", "Nothing moves: OtterCNC never runs a Haas. The machinist loads the file at the "
                                      "control, sets the work offset on the stock and proves it out.",
                      short="Nothing moves: the machinist loads and proves it out."))
    elif action == "machine.configure":
        for ch in detail.get("changes") or []:
            out.append(_r("warn", "configuration", f"{ch['key']}: {ch['before']} becomes {ch['after']}. Travel and spindle "
                                                   f"limits follow the configuration: if it does not match the real machine, "
                                                   f"the soft limits can let it drive into an end stop or plan speeds it cannot reach.", short=f"{ch['key']}: {ch['before']} becomes {ch['after']}."))
    return out


def _job_risks(app, params: dict, detail: dict, zones: list, bb) -> list[dict]:
    import flowrules
    out = []
    mode = params.get("mode") or detail.get("mode")
    job = app.jobs.status()
    missing = _work_zero_missing(app)
    if missing:
        out.append(_r("stop", "work_zero", f"Work zero {''.join(missing)} is not set: the program has no place on the stock. "
                                           f"Jog to the stock's front-left top corner and set work zero.", short=f"Work zero {''.join(missing)} is not set."))
    if job.get("loaded"):
        g = flowrules.cut_gates(app.svc.status(), job)
        key = "air" if mode == "air" else ("real_comp" if app.jobs.want_comp(params.get("comp")) else "real")
        gate = g.get(key)
        if gate and gate["code"] not in ("not_connected", "tripped", "unhomed", "router_tick", "not_previewed"):
            out.append(_r("stop", f"gate_{gate['code']}", gate["text"]))
        if mode == "air" and gate and gate["code"] == "not_previewed":
            out.append(_r("info", "preview", "Nobody has played this path preview through on screen; the approval card "
                                             "draws the path for the person to check before they approve."))
    if bb:
        out += _limits(app, *bb) + _near_zones(zones, *bb)
    name, doc = linked_doc(app)
    items = _setup_items(doc)
    tool = tool_words(app)
    if doc is None:
        out.append(_r("warn", "tool_length", f"This program is not from a job whose setup OtterCNC recorded, so it cannot "
                                             f"tell whether {tool} is in the spindle or whether Z zero was set with it. "
                                             f"A different tool or stick-out puts every depth off by the difference.", short="No recorded setup: OtterCNC cannot confirm the tool or Z zero."))
    else:
        if not items.get("tool"):
            out.append(_r("warn", "tool_length", f"Job {name}'s setup does not record that {tool} is in the spindle: if "
                                                 f"another tool or stick-out is in, every depth is off by the difference in length.", short="Setup does not record the tool in the spindle."))
        if not items.get("zero"):
            out.append(_r("warn", "work_zero", f"Job {name}'s setup does not record that work zero was set on this stock "
                                               f"with this tool (its Zero page).", short="Setup does not record work zero on this stock."))
        if not items.get("clamps"):
            out.append(_r("warn", "clamps", f"Job {name}'s setup does not record that the stock is clamped outside the cut.", short="Setup does not record the clamps."))
    try:
        for w in (app.twin.fixtures_snapshot() or {}).get("warnings") or []:
            out.append(_r("warn", "clamps", f"The camera estimates: {w.get('text') if isinstance(w, dict) else w}."))
    except Exception:  # noqa: BLE001 - vision is an estimate; its failure is not a risk of the action
        pass
    if mode == "real":
        out.append(_r("warn", "spindle", "OtterCNC cannot switch or see a hand-switched router: the person confirms on "
                                         "the card that it is on at speed. A plunge with it off breaks the cutter.", short="Confirm the router is on at speed: OtterCNC cannot see it."))
    elif mode == "air":
        out.append(_r("info", "spindle", f"The air cut runs the whole program {app.jobs.air_mm:g} mm above the work. "
                                         f"The first air cut is run with the router off."))
    return out


def _resume_risks(app, params: dict, detail: dict, zones: list, bb) -> list[dict]:
    """A resume at a line: the job's own risks (gates, limits, zones, setup, router), plus the re-entry."""
    mode = detail.get("mode") or params.get("mode") or (app.jobs.stop_offer() or {}).get("mode")
    out = [r for r in _job_risks(app, {**params, "mode": mode}, detail, zones, bb)
           if not r["check"].startswith("gate_")]  # a whole-run gate (preview, air cut) is the resume's own check
    offer = app.jobs.stop_offer() if params.get("after_stop", True) is not False else None
    line = detail.get("from_line") or params.get("from_line") or (offer or {}).get("line")
    out.append(_r("warn", "reentry", f"It starts at line {line or '?'} with Z up to the job's clear height, XY over the "
                                     f"entry point, then a plunge at the job's plunge feed: if the stock, a clamp or "
                                     f"the tool moved since the stop, the plunge lands somewhere else.",
                  short="Re-entry plunges at the stop point: nothing may have moved since."))
    if mode == "real" and detail.get("after_stop"):
        out.append(_r("warn", "untouched", "The person ticks that the tool and stock were not touched since the stop; "
                                           "a bumped part or a changed bit puts the rest of the cut off.",
                      short="Confirm the tool and stock were not touched."))
    return out


def _zero_risks(app, action: str, params: dict, detail: dict) -> list[dict]:
    out = []
    axes = str(params.get("axes") or detail.get("axes") or "").upper()
    if app.jobs.air_done():
        out.append(_r("warn", "air_cut", "The air cut done at the current zero stops counting: the real cut needs a new "
                                         "air cut at this zero.", short="The air cut stops counting at a new zero."))
    if "Z" in axes:
        name, doc = linked_doc(app)
        if doc is not None and not _setup_items(doc).get("tool"):
            out.append(_r("warn", "tool_length", f"Z zero is the tool tip's height. Job {name}'s setup does not record that "
                                                 f"{tool_words(app)} is in the spindle: zero with another tool and every "
                                                 f"depth is off by the difference in length.", short="Setup does not record the tool in the spindle."))
        elif doc is None:
            out.append(_r("info", "tool_length", f"Z zero is the tip of whatever is in the spindle now; cut with that same "
                                                 f"tool at the same stick-out, or set Z again."))
    after = detail.get("after") or {}
    chk = app.jobs.check_at(after) if all(after.get(a) is not None for a in "XYZ") else None
    for mode in ("air", "real"):
        r = (chk or {}).get(mode) or {}
        if r and not r.get("ok"):
            jid = getattr(app.jobs.job, "id", "the loaded program")
            out.append(_r("warn", f"zero_{mode}_check", f"At this zero the {mode} cut of {jid} would be refused: "
                                                         f"{r.get('error')}. Move over the stock's corner first.", short=f"At this zero the {mode} cut would be refused."))
    out.append(_r("info", "work_zero", "No motion; every later cut is placed from this zero."))
    return out


def _keepout_set_risks(app, detail: dict) -> list[dict]:
    out = []
    z = detail.get("zone") or {}
    link = getattr(app.svc, "link", None)
    pos = link.status.mpos if link is not None and link.status is not None else None
    if pos is not None and z:
        inside = all(z.get(a) is None or z[a][0] <= pos[i] <= z[a][1] for i, a in enumerate("xyz"))
        if inside:
            out.append(_r("warn", "keep_out", "The machine stands inside this zone now: it can only move out of it."))
    chk = (app.jobs.status() or {}).get("check") or {}
    r = chk.get("real") or {}
    if r.get("ok") and r.get("lo") and r.get("hi") and z:
        lo, hi = r["lo"], r["hi"]
        hit = all(z.get(a) is None or (z[a][0] < hi[i] and lo[i] < z[a][1]) for i, a in enumerate("xyz"))
        if hit:
            out.append(_r("warn", "keep_out", "The loaded program's path enters this zone: its run will be refused."))
    out.append(_r("info", "keep_out", "A keep-out zone only restricts motion: moves and cuts that cross it are refused."))
    return out


def blocking(rs: list[dict]) -> list[dict]:
    return [r for r in rs if r["level"] == "stop"]


def words(rs: list[dict]) -> list[str]:
    return [f"{r['level'].upper()}: {r['text']}" for r in rs]


def safe(fn, *a: Any) -> list[dict]:
    """risks() for a card or a dry run; its own failure is reported, never raised."""
    try:
        return fn(*a)
    except Exception as exc:  # noqa: BLE001
        return [_r("warn", "risk_check", f"OtterCNC could not work out this action's risks ({exc}); check by hand.", short="Risk check failed: check by hand.")]
