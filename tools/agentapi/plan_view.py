"""A plan as an assistant can read it: a few kB, not the 0.7 to 1.9 MB the page draws from (every move)."""
from __future__ import annotations

LIST_MAX = 12


def summary(plan: dict) -> dict:
    feats = plan.get("features") or {}
    names = {f.get("id"): f for f in ((plan.get("job_spec") or {}).get("features") or [])}
    rows = []
    for fid, c in (plan.get("choices") or {}).items():
        f, spec, c = feats.get(fid) or {}, names.get(fid) or {}, c or {}   # no choice: the feature has no plan (see errors)
        rows.append({"id": fid, "kind": spec.get("kind"), "depth_mm": spec.get("depth"), "tool": c.get("tool"),
                     **({"cleared_first_with": c["clearing"]["tool"]} if c.get("clearing") else {}),
                     "dial": c.get("dial"), "rpm": c.get("rpm"), "step_down_mm": c.get("ap_mm"), "strategy": c.get("strategy"),
                     "feed_mm_min": c.get("feed_clear"), "limited_by": c.get("binding"), "time_s": c.get("time_s"),
                     "predicted_error_mm": c.get("pred_error_mm"), "tolerance_mm": f.get("tolerance_mm"),
                     "confidence": f.get("confidence")})
    nt = plan.get("next_test") or {}
    out = {"plan_id": plan.get("plan_id"), "machine": plan.get("machine"), "ok": plan.get("ok"),
           "errors": plan.get("errors") or [], "warnings": (plan.get("warnings") or [])[:LIST_MAX],
           "no_plan": plan.get("no_plan") or [], "time_s": plan.get("predicted_time_s"),
           "cut_order": plan.get("cut_order"), "features": rows,
           "programs": [{"tool": j.get("tool"), "dials": j.get("dials"), "moves": j.get("moves")} for j in plan.get("jobs") or []],
           "test_that_would_help_most": {k: nt.get(k) for k in ("test", "param", "confidence")} if nt else None,
           "more": "section='search' (why these choices), 'stack' (what it sits on), 'profile' (the machine values "
                   "used), or 'feature' with feature=<id> (everything about one feature)"}
    return {k: v for k, v in out.items() if v is not None}


def section(plan: dict, what: str, feature: str | None = None) -> dict:
    if what == "feature":
        feats = plan.get("features") or {}
        if feature not in feats:
            raise KeyError(f"feature: one of {', '.join(feats)}")
        return {"feature": feature, **(feats[feature] or {}), "choice": (plan.get("choices") or {}).get(feature)}
    if what == "search":
        return {"search": {fid: {**(s or {}), "frontier": ((s or {}).get("frontier") or [])[:LIST_MAX],
                                 "frontier_size": len((s or {}).get("frontier") or [])}
                           for fid, s in (plan.get("search") or {}).items() if feature in (None, fid)}}
    if what == "stack":
        return {"stack": plan.get("stack")}
    return {"profile_reads": plan.get("profile_reads"), "machine": plan.get("machine")}
