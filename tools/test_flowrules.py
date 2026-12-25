"""The job flow's rules on the server (flowrules.py) give the page's answers: one table of cases
(studio/test/data/flow_cases.json, made by the page's flow_logic.js and run against it in
studio/test/flowcases.test.mjs), and the cut gates the page's Cut step words (control_run.js)."""
import json
from pathlib import Path

import pytest

import flowrules as FR

TABLE = json.loads((Path(__file__).parent / "studio" / "test" / "data" / "flow_cases.json").read_text())
CASES, RUNS = TABLE["cases"], TABLE["runs"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_step_states_match_the_page(case):
    want = case["expect"]
    assert FR.step_states(case["doc"]) == want["steps"]
    assert FR.check_blocked(case["doc"]) == want["check_blocked"]
    assert FR.program_stale(case["doc"]) == want["program_stale"]


@pytest.mark.parametrize("case", RUNS, ids=[c["name"] for c in RUNS])
def test_cut_from_run_matches_the_page(case):
    """What the page records in the job from a run (cutFromRun) is what studio_next_step counts."""
    assert FR.cut_from_run(case["job"], case["js"], "now") == case["expect"]


BENCH = {"connected": True, "tripped": None, "busy": None, "homed": True}
OK_CHECK = {"air": {"ok": True}, "real": {"ok": True}, "real_comp": {"ok": True}}


def _job(**kw):
    return {"loaded": True, "running": False, "dfm_ok": True, "check": OK_CHECK, "previewed": False,
            "air_done": False, "carried": {}, **kw}


@pytest.mark.parametrize("bench,job,air,real", [
    ({**BENCH, "connected": False}, _job(), "not_connected", "not_connected"),
    ({**BENCH, "tripped": "position error"}, _job(), "tripped", "tripped"),
    ({**BENCH, "busy": "job x (air)"}, _job(), "busy", "busy"),
    (BENCH, _job(running=True), "running", "running"),
    ({**BENCH, "homed": False}, _job(), "unhomed", "unhomed"),
    (BENCH, _job(check={"air": {"ok": False, "error": "X out of travel"}, "real": {"ok": True}}), "air_check", "no_air_cut"),
    (BENCH, _job(check=None), "air_check", "real_check"),
    (BENCH, _job(), "not_previewed", "no_air_cut"),
    (BENCH, _job(previewed=True), None, "no_air_cut"),
    (BENCH, _job(dfm_ok=False, previewed=True), None, "unchecked_program"),
    (BENCH, _job(previewed=True, air_done=True), None, "router_tick"),
    (BENCH, _job(carried={"previewed": True, "air_done": True}), None, "router_tick"),
])
def test_cut_gates_order(bench, job, air, real):
    g = FR.cut_gates(bench, job)
    assert (g["air"] or {}).get("code") == air
    assert g["real"]["code"] == real
    for k in ("air", "real", "real_comp"):
        if g[k]:
            assert g[k]["text"] and "{" not in g[k]["text"]


def test_gate_text_carries_the_check_detail():
    g = FR.cut_gates(BENCH, _job(check={"air": {"ok": False, "error": "Z below travel"}}))
    assert "Z below travel" in g["air"]["text"]
    g = FR.cut_gates({**BENCH, "homed": False}, _job())
    assert "keep-out" in g["air"]["text"]


def test_the_page_words_every_gate_code():
    """control_run.js gateWords has a line for each code the server sends (else the page would show a code)."""
    js = (Path(__file__).parent / "studio" / "js" / "ws" / "control_run.js").read_text()
    for code in FR.GATE_TEXT:
        assert f"case '{code}'" in js, code
