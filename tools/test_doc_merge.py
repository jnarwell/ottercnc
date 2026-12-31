"""The person and their assistant change one job at the same time (studio/js/ws/docmerge.js): both changes
are kept. Until build 42 the first clash refused every later save of that job, with no message."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).parent / "studio" / "js" / "ws" / "docmerge.js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")


def feat(i, tol, depth=3):
    return {"id": i, "name": i.upper(), "depth": depth, "intent": {"tolerance_mm": tol, "finish": "machined"}}


def doc(feats=None, **job):
    return {"name": "Cover", "machine": "m", "setups": [{"id": "s", "features": feats or [feat("a", .05), feat("b", .05)], "stock": {"z": 3, "sides": 15}}],
            "job": {"material": "6061", "plan": None, "stale": ["plan", "setup", "cut", "check"], "log": [], **job}}


def merge(base, mine, theirs):
    src = f"import {{ mergeDocs }} from {json.dumps(JS.as_uri())}; console.log(JSON.stringify(mergeDocs(...{json.dumps([base, mine, theirs])})))"
    r = subprocess.run(["node", "--input-type=module", "-e", src], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_a_tolerance_typed_while_the_assistant_plans_is_kept_and_the_plan_is_due_again():
    planned = doc(plan={"alt": "balanced", "ok": True}, stale=["setup", "cut", "check"])
    r = merge(doc(), doc([feat("a", .3), feat("b", .05)]), planned)
    d = r["doc"]
    assert d["setups"][0]["features"][0]["intent"]["tolerance_mm"] == .3 and d["job"]["plan"]["ok"]
    assert "plan" in d["job"]["stale"] and r["clash"] == []


def test_a_setup_tick_does_not_make_the_assistants_plan_due_again():
    planned = doc(plan={"alt": "balanced", "ok": True}, stale=["setup", "cut", "check"])
    d = merge(doc(), doc(setup={"items": {"material": True}}), planned)["doc"]
    assert "plan" not in d["job"]["stale"] and d["job"]["setup"]["items"]["material"]


def test_both_change_the_same_number_and_the_persons_stands_by_name():
    r = merge(doc(), doc([feat("a", .3), feat("b", .05)]), doc([feat("a", .1), feat("b", .2)]))
    f = r["doc"]["setups"][0]["features"]
    assert [x["intent"]["tolerance_mm"] for x in f] == [.3, .2]
    assert r["clash"] == ["setups > s > features > A > intent > tolerance_mm"]


def test_a_feature_one_side_adds_or_removes_stays_added_or_removed():
    r = merge(doc(), doc([feat("a", .05)]), doc([feat("a", .05), feat("b", .05), feat("c", .1)]))
    assert [x["id"] for x in r["doc"]["setups"][0]["features"]] == ["a", "c"]
    r = merge(doc(), doc([feat("a", .05), feat("b", .4)]), doc([feat("a", .05)]))   # removed there, edited here
    assert [x["id"] for x in r["doc"]["setups"][0]["features"]] == ["a", "b"]


def test_both_logs_are_kept():
    d = merge(doc(log=[{"t": 1}]), doc(log=[{"t": 1}, {"t": 2}]), doc(log=[{"t": 1}, {"t": 3}]))["doc"]
    assert d["job"]["log"] == [{"t": 1}, {"t": 3}, {"t": 2}]
