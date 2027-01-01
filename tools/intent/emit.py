"""Write a solved plan as job folders the existing runner (tools/jobrun.py) accepts:

    <out>/<job>/job.nc        G21 G90 G1-only program (cam.gcode subset), M0 before a dial change
    <out>/<job>/job.json      name, stock, tool, dfm_ok, comp (+ comp_um from the profile), dials
    <out>/<job>/dfm.txt       cam.dfm.check's report (first line ends ": OK" or ": NOT OK")
                              plus the solver's per-feature reasons
    <out>/<job>/explain.json  per feature and per segment: binding, margins, predictions,
                              confidence, what it rests on, which Learn test would help

One folder per tool (the runner has no tool change). The program is parsed back with
cam.gcode.parse before anything is written, and the dfm verdict is cam.dfm.check's own.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from cam import dfm, gcode, geom
from cam.jobs import Job
from cam.tools import RAPID_Z
from intent import compensate, spec as S
from intent.solve import Plan, ToolJob


class EmitRefused(ValueError):
    pass


def program_dir_name(name: str) -> str:
    """A tool job's folder: its name with anything but letters, digits, '_', '.' and '-' made '-'. The
    program id is this folder's path and the runner reads ids as one word ("job <id> (air)"), so a
    setup named "Setup 2 (top face up)" posts as Setup-2-top-face-up-201. A name already safe is kept."""
    s = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(name)).strip("-")
    return s if s.strip(".") else "program"  # "." or ".." would put the program a folder up


def write_gcode(name: str, moves: list, header: list[str], pauses: dict[int, str], decimals: int = 3,
                kept: list | None = None) -> str:
    """cam.gcode.write's format, plus a comment and M0 before move index i for each pause.
    Pauses only ever fall where the previous op has retracted to safe Z.
    kept: when a list, gets the index of every move written as a line (a move that changes nothing
    at `decimals` is dropped), so per-move data can be lined up with the program's moves."""
    c = gcode._comment
    out = [f"({c(name)})"] + [f"({c(h)})" for h in header] + ["G21 G90 G17 G94"]
    last = {"X": None, "Y": None, "Z": None, "F": None}
    if moves:
        z0 = f"{moves[0][2]:.{decimals}f}"
        out.append(f"G1 Z{z0} F{RAPID_Z:g}")
        last["Z"], last["F"] = z0, f"{RAPID_Z:g}"
    for i, (x, y, z, f) in enumerate(moves):
        if i in pauses:
            out += [f"({c(pauses[i])})", "M0"]
        w = []
        for k, v in (("X", x), ("Y", y), ("Z", z)):
            s = f"{v:.{decimals}f}"
            if last[k] != s:
                w.append(f"{k}{s}")
                last[k] = s
        if not w:
            continue
        if kept is not None:
            kept.append(i)
        fs = f"{f:g}"
        if last["F"] != fs:
            w.append(f"F{fs}")
            last["F"] = fs
        out.append("G1 " + " ".join(w))
    out.append("M2")
    return "\n".join(out) + "\n"


def _cam_job(plan: Plan, tj: ToolJob) -> Job:
    st = plan.spec.stock
    return Job(tj.name, geom.Stock(st["x"], st["y"], st["z"], st["material"]), tj.tool, [q.op for q in tj.ops])


def _check_pauses(tj: ToolJob, moves: list) -> None:
    for i in tj.pauses:
        prev = moves[i - 1] if i > 0 else None
        if prev is not None and prev[2] < 0:
            raise EmitRefused(f"{tj.name}: a pause would fall below the top face (move {i})")


def _plan_s(plan: Plan, tj: ToolJob) -> float:
    """The plan's predicted time for the features this tool job cuts (seconds)."""
    fids = dict.fromkeys(q.feature.id for q in tj.ops)
    rows = [(plan.features.get(f) or {}).get("chosen") or {} for f in fids]
    return float(sum(c.get("path_s") or c.get("time_s") or 0.0 for c in rows))


def explain_doc(plan: Plan, tj: ToolJob, cycle_s: float, segments: list | None = None) -> dict:
    """segments: the explain rows of the moves the program kept (write_gcode drops a move that does
    not change X, Y or Z at 3 decimals), so they line up 1:1 with the lines job.nc moves on."""
    fids = []
    for q in tj.ops:
        if q.feature.id not in fids:
            fids.append(q.feature.id)
    return {
        "job": tj.name, "tool": tj.tool.key, "tool_name": tj.tool.name, "dials": tj.dials,
        "material": plan.spec.stock["material"], "machine": plan.profile.id,
        "predicted_cycle_s": round(cycle_s, 1),
        "features": {fid: plan.features[fid] for fid in fids},
        "segments": tj.segments if segments is None else segments,
        # drilling: one canned cycle per hole; each segment's "cycle" is its index here (a mill's post
        # writes G81 / G73 / G83 from these; the router program has them expanded into moves)
        **({"cycles": [c.to_dict() for c in tj.cycles]} if tj.cycles else {}),
        "next_test": plan.report.get("next_test"),
        "optimize": {"tried": plan.report["tried"], "wall_s": plan.report["wall_s"]},
        "lost_motion_comp": ({"by": "runner (tools/lostmotion.py via job.json comp/comp_um)",
                              "comp_um": compensate.lost_motion_amount(plan.profile)}
                             if plan.spec.lost_motion_comp else None),
        "warnings": plan.warnings,
    }


def emit(plan: Plan, out_dir: Path, progress=None) -> list[dict]:
    """Write every tool job of the plan under out_dir. Returns each job's job.json content
    (+ "dir"). Refuses an infeasible plan. progress(fraction, stage) per tool job."""
    if not plan.ok:
        raise EmitRefused("plan is not feasible: " + "; ".join(plan.errors))
    out_dir = Path(out_dir)
    metas = []
    for k, tj in enumerate(plan.jobs):
        n = len(plan.jobs)
        step = (lambda f, k=k, tj=tj: progress((k + 0.9 * f) / n, f"post {k + 1}/{n}: {tj.name} (DFM check)")) \
            if progress else None
        if step:
            step(0.0)
        job = _cam_job(plan, tj)
        st_ = plan.spec.stack
        below = max(0.3, st_.below_mm()) if st_ is not None else 0.3
        if tj.cycles and st_ is not None and st_.under in ("parallels", "open"):
            # a through hole is drilled until the drill's point is out of the bottom, into the open
            below = max(below, -min(c.z for c in tj.cycles) - float(plan.spec.stock["z"]) + 1e-6)
        under = {"sheet": "the sacrificial sheet", "parallels": "the space under the stock",
                 "open": "the space under the stock"}.get(st_.under if st_ is not None else "", "the spoilboard")
        rep = dfm.check(job, progress=step, below_mm=below, under=under)
        if progress:
            progress((k + 0.95) / n, f"post {k + 1}/{n}: {tj.name} (writing)")
        moves = job.moves()
        _check_pauses(tj, moves)
        mill = plan.profile.kind == "mill"
        speeds = list(dict.fromkeys(f"S{q.rpm:.0f}" for q in tj.ops))
        hdr = [f"stock {job.stock.x}x{job.stock.y}x{job.stock.z} mm {job.stock.material}",
               f"tool {tj.tool.name}",
               f"spindle {' then '.join(speeds)} (the machine's post writes it)" if mill
               else f"router dial {tj.dials[0]} first; dials in order {tj.dials}",
               "work zero: stock lower-left corner, top face",
               "generated by OtterCNC" + ("" if mill else "; spindle by hand"),
               # the plan's own time for this tool's features (what the Plan step shows); the DFM
               # check's is a generic estimate (10000 rpm, top feed) and disagreed (round 2, n12)
               f"DFM {'OK' if rep.ok else 'NOT OK'}; est. {_plan_s(plan, tj) / 60:.1f} min by the plan"]
        kept: list = []
        text = write_gcode(tj.name, moves, hdr, tj.pauses, kept=kept)
        # explain rows for the moves written (a Haas post reads the plan's speed per move from them:
        # a pocket whose finish repeats a point at 3 decimals left them 11 rows out, so no S at all)
        segs_ex = [tj.segments[i] for i in kept] if len(tj.segments) == len(moves) else tj.segments
        segs = gcode.parse(text)  # refuses anything outside the runner's subset
        if not segs:
            raise EmitRefused(f"{tj.name}: empty program")
        d = out_dir / program_dir_name(tj.name)
        d.mkdir(parents=True, exist_ok=True)
        (d / "job.nc").write_text(text)
        lines = [rep.text(),
                 "  note   the 'predict' lines above are cam.dfm's generic estimate (10000 rpm assumed, the op's top "
                 "feed); the 'intent' lines below are this plan's, per explain.json"]
        for fid, fx in explain_doc(plan, tj, rep.cycle_s, segs_ex)["features"].items():
            ch = fx["chosen"]
            lines.append(f"  intent {fid}: #{ch['tool']} dial {ch['dial']} ap {ch['ap_mm']} ae {ch['ae_frac']} "
                         f"{ch['strategy']}; binding {fx['binding']}; predicted +/-{fx['predicted_error_mm']:.3f} "
                         f"of +/-{fx['tolerance_mm']:.3f} mm ({fx['confidence']})")
        (d / "dfm.txt").write_text("\n".join(lines) + "\n")
        st = plan.spec.stock
        meta = {"name": tj.name, "stock": {"x": st["x"], "y": st["y"], "z": st["z"], "material": st["material"]},
                "tool": tj.tool.key, "tool_dia_mm": tj.tool.dia, "tool_name": tj.tool.name, "tool_kind": tj.tool.kind, "dfm_ok": rep.ok, "comp": bool(plan.spec.lost_motion_comp),
                "lines": text.count("\n"), "router_dial": tj.dials[0], "dials": tj.dials,
                "cycle_min": round(rep.cycle_s / 60, 2), "planner": "intent", "explain": "explain.json",
                "intent": S.to_dict(plan.spec), "machine": plan.profile.id, "machine_kind": plan.profile.kind}
        if plan.spec.lost_motion_comp:
            meta["comp_um"] = compensate.lost_motion_amount(plan.profile)
        (d / "job.json").write_text(json.dumps(meta, indent=1))
        (d / "explain.json").write_text(json.dumps(explain_doc(plan, tj, rep.cycle_s, segs_ex), separators=(",", ":"), default=_json))
        metas.append({**meta, "dir": str(d), "dfm_text": rep.text()})
    return metas


def _json(o):
    if hasattr(o, "item"):
        return o.item()
    raise TypeError(f"not JSON: {type(o).__name__}")
