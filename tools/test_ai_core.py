"""What stopped a real Claude from getting a new user to a cut (2026-12-30), each held shut."""
import asyncio
import base64
import json

import pytest

from agentapi import files as F, plan_view as PV
from agentapi.client import Client
from agentapi.mcp_server import build
from agentapi.schemas import DraftHole
from agentapi.testing import AGENT, req, sim_app_server


def tools():
    return asyncio.run(build(Client("http://localhost:1")).list_tools())


def test_a_hole_nobody_graded_is_sent_ungraded():
    """The schema stamped every hole 'fit' (0.02 mm), so the server never opened it to what the machine holds."""
    assert "matters" not in DraftHole(x=1, y=1, dia=6).model_dump(exclude_none=True)


def test_every_tool_is_quiet_or_asking_and_none_that_moves_is_quiet():
    from studioapi import terminal as T
    ts = tools()
    assert sorted(T.QUIET_TOOLS + T.ASKING_TOOLS) == sorted(t.name for t in ts)
    destructive = {t.name for t in ts if t.annotations.destructive_hint}
    assert destructive - {"studio_hold", "studio_stop"} <= set(T.ASKING_TOOLS)


def test_permissions_are_written_and_the_persons_own_are_kept(tmp_path):
    from studioapi import terminal as T
    f = tmp_path / ".claude" / "settings.json"
    f.parent.mkdir()
    f.write_text(json.dumps({"model": "opus", "permissions": {"allow": ["Bash(ls)"], "deny": ["Read(x)"]}}))
    for _ in range(2):
        T.write_workdir({"command": "x"}, tmp_path)
    d = json.loads(f.read_text())
    assert d["model"] == "opus" and d["permissions"]["deny"] == ["Read(x)"]
    assert d["permissions"]["allow"].count("Bash(ls)") == 1 and d["enabledMcpjsonServers"] == ["ottercnc"]
    assert "mcp__ottercnc__studio_next_step" in d["permissions"]["allow"]
    assert not any("request_motion" in x or "*" in x for x in d["permissions"]["allow"])


def test_a_part_file_is_read_by_its_path(tmp_path):
    p = tmp_path / "Bracket 1.STEP"
    p.write_bytes(b"ISO-10303-21;")
    name, b = F.b64(str(p), None, None, F.STEP)
    assert name == "Bracket 1.STEP" and base64.b64decode(b) == b"ISO-10303-21;"
    for path, kinds, why in ((str(tmp_path / "no.step"), F.STEP, "no file"), ("a.step", F.STEP, "full path"),
                             (str(tmp_path / "id_rsa"), F.STEP, "reads .step"), (str(p), F.DRAWINGS, "reads .svg")):
        with pytest.raises(F.FileError, match=why):
            F.b64(path, None, None, kinds)
    with pytest.raises(F.FileError, match="one of them"):
        F.b64(None, None, "x", F.STEP)


def test_the_plan_summary_is_small_and_says_what_matters():
    plan = {"plan_id": "p", "ok": True, "errors": [], "predicted_time_s": 9, "choices": {"a": {"tool": "201", "ap_mm": 1, "binding": "deflection"}},
            "features": {"a": {"tolerance_mm": .05, "confidence": "estimated"}}, "job_spec": {"features": [{"id": "a", "kind": "pocket", "depth": 3}]},
            "search": {"a": {"frontier": [{"x": 1}] * 500}}, "jobs": [{"tool": "201", "dials": [4], "moves": 9, "segments": [{"i": 1}] * 50_000}]}
    s = PV.summary(plan)
    assert len(json.dumps(s)) < 3000 and s["features"][0]["limited_by"] == "deflection" and s["features"][0]["kind"] == "pocket"
    assert len(PV.section(plan, "search")["search"]["a"]["frontier"]) == PV.LIST_MAX
    with pytest.raises(KeyError, match="one of a"):
        PV.section(plan, "feature", "zz")


def test_without_a_machine_nothing_is_planned_on_the_shipped_example(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        code, out = req(port, "POST", "/api/jobs/p/draft", {"new": True, "draft": {"thickness": 6, "outline": {"rect": [40, 30]}}}, agent=AGENT)
        assert code == 409 and "no machine is added" in out["error"]
        assert not app.jobs.running()


def test_a_failed_check_says_why(tmp_path):
    from jobrun import dfm_errors
    (tmp_path / "dfm.txt").write_text("DFM: S: NOT OK\n  ERROR  1 moves enter material steeper than 3 deg\n  info   x\n" + "  ERROR  b\n" * 9)
    e = dfm_errors(tmp_path)
    assert e[0] == "1 moves enter material steeper than 3 deg" and e[-1] == "and 2 more" and len(e) == 9
    assert "never checked" in dfm_errors(tmp_path / "none")[0]


def test_a_simulated_run_goes_past_a_dial_change(tmp_path):
    """An M0 waited for a person nobody was: every program with a dial or tool change timed out."""
    import simjob
    d = tmp_path / "jobs" / "2026-12-30" / "dial"
    d.mkdir(parents=True)
    (d / "job.nc").write_text("G21 G90 G17 G94\nG1 Z3 F500\nG1 X10 F1000\n(dial 6)\nM0\nG1 X20 F1000\nM0\nG1 X0 F1000\nM30\n")
    (d / "dfm.txt").write_text("DFM: dial: OK\n")
    (d / "job.json").write_text(json.dumps({"dfm_ok": True}))
    r = simjob.run(d, "air", speed=20, timeout_s=25)
    assert r["state"] == "done" and not r["tripped"] and len(r["pauses"]) == 2, r


def test_a_problem_report_says_what_happened_and_keeps_names_and_secrets_out(tmp_path, monkeypatch):
    import getpass
    from pathlib import Path
    from studioapi import report, settings as S
    with sim_app_server(tmp_path) as (port, app):
        S.update(app, {"assistant": {"enabled": True}})
        tok = S.load(app)["assistant"]["token"]
        app.svc.note(f"opened {Path.home()}/Desktop/secret part.step with token={tok} for a.b@example.org by {getpass.getuser()}")
        code, _ = req(port, "GET", "/api/flow/next", agent=AGENT)
        assert code == 200
        assert req(port, "POST", "/api/report", {"said": "x"}, agent=AGENT)[0] == 403
        code, r = req(port, "POST", "/api/report", {"said": "The hole came out wrong\nmore"})
        assert code == 200, r
    blob = r["text"] + r["url"]
    for bad in (tok, str(Path.home()), "example.org", getpass.getuser()):
        assert bad not in blob, bad
    assert r["title"] == "The hole came out wrong" and "secret part.step" in r["text"] and "### Last notes" in r["text"]
    assert r["url"].startswith("https://github.com/jnarwell/ottercnc/issues/new?") and len(r["url"]) <= report.URL_MAX


def test_a_long_report_still_fits_the_link(tmp_path):
    from studioapi import report
    with sim_app_server(tmp_path) as (_port, app):
        for i in range(80):
            app.svc.note("x" * 300 + str(i))
        from types import SimpleNamespace
        r = report.build(app, SimpleNamespace(_events=[]), "é" * 4000)
    assert r["cut"] and len(r["url"]) <= report.URL_MAX and len(r["text"]) > 7000


def test_learn_state_is_readable_and_one_test_comes_in_full():
    from agentapi import mcp_server as M
    t = {"id": "a", "title": "A", "why": "w", "minutes": 1, "setup": [{"text": "x" * 9000}], "equipment": [{"id": "computer", "label": "C"}]}
    row = M._test_row(t)
    assert row == {"id": "a", "title": "A", "why": "w", "minutes": 1, "equipment": ["computer"]}


def test_a_plan_that_cannot_be_made_can_still_be_read():
    from agentapi import plan_view as PV
    plan = {"ok": False, "errors": ["a: too wide"], "choices": {"a": None, "b": {"tool": "201"}}, "features": {"a": None, "b": {}},
            "search": {"a": None}}
    s = PV.summary(plan)
    assert s["errors"] == ["a: too wide"] and [f["tool"] for f in s["features"]] == [None, "201"]
    assert PV.section(plan, "feature", "a")["choice"] is None and PV.section(plan, "search")["search"]["a"]["frontier_size"] == 0


def test_one_machines_measurements_are_not_given_as_anothers():
    from agentapi import mcp_server as M
    m = {"name": "Shapeoko 4 XL", "junction_deviation_mm": .02, "source": "a file",
         "axes": {"X": {"steps_per_mm": 40.0, "max_rate_mm_min": 1e4, "accel_mm_s2": 500.0, "travel_mm": 865.0, "lost_motion_um": 129.2}}}
    a = M._own_model(m, {"name": "Shapeoko 4 XL (stock)", "travel": {"x": 850}})
    assert a["axes"]["X"] == {"steps_per_mm": 40.0, "max_rate_mm_min": 1e4, "accel_mm_s2": 500.0, "travel_mm": 850}
    b = M._own_model(m, {"name": "Onefinity", "travel": {"x": 816}})
    assert b["axes"]["X"] == {"travel_mm": 816} and "connect" in b["source"]


def test_an_accent_in_an_id_is_escaped_once():
    from agentapi.client import _escaped
    assert _escaped("/api/x/caf\u00e9 sign?a=1") == "/api/x/caf%C3%A9%20sign?a=1"
    assert _escaped("/api/x/caf%C3%A9") == "/api/x/caf%C3%A9"


def test_text_can_be_centred_and_the_layout_says_where_the_part_sits():
    from studioapi import draft as D
    doc = D.apply(D.blank_doc("p"), {"thickness": 6, "material": "mdf", "outline": {"rect": [60, 40]},
                                     "text": [{"text": "JM", "x": 30, "y": 20, "height": 15, "center": True}]})
    lay = D.layout(doc["setups"][0])
    t = next(f for f in lay["features"] if f["name"] == "Text JM")
    assert t["middle"] == [30, 20] and lay["part"]["middle"] == [30, 20]
    assert lay["part_zero_from_work_zero"] == [15, 15] and lay["stock_mm"] == [90, 70, 6]
    from studioapi import features as F
    tid = t["id"]
    doc2, _ = F.apply(doc, {"op": "update", "id": tid, "x": 20, "y": 15, "center": True, "height": 10, "font": "condensed"})
    t2 = next(f for f in D.layout(doc2["setups"][0])["features"] if f["id"] == tid)
    assert t2["middle"] == [20, 15]


def test_the_layout_agrees_with_the_written_program():
    """The two ways to the same answer: a hole's middle from the layout, and from the planner's own spec."""
    from studioapi import draft as D, setupview as SV
    doc = D.apply(D.blank_doc("p"), {"thickness": 6, "material": "mdf", "outline": {"rect": [60, 40]}, "holes": [{"x": 54, "y": 34, "dia": 5}]})
    s, lay = doc["setups"][0], D.layout(doc["setups"][0])
    spec, _ = SV.page_spec(s, ["102"], "shapeoko-4xl")
    g = next(f for f in spec["features"] if f["kind"] == "bore")["geometry"]
    h = next(f for f in lay["features"] if f["name"] == "Hole1")
    assert [g["cx"], g["cy"]] == [h["middle"][0] + lay["part_zero_from_work_zero"][0], h["middle"][1] + lay["part_zero_from_work_zero"][1]]


def test_a_drafted_parts_tabs_have_stock_to_hold_on_to():
    """5 mm of stock round the part was narrower than the 6.35 mm groove: every tab ended in air."""
    from cam.tools import TOOLS
    from studioapi import draft as D
    doc = D.apply(D.blank_doc("p"), {"thickness": 6, "material": "mdf", "outline": {"rect": [60, 40]}})
    widest = max(t.dia for t in TOOLS.values() if t.kind == "flat" and t.dia < 7)
    assert doc["setups"][0]["stock"]["sides"] >= widest + 5


def test_a_warning_reaches_the_assistant_when_the_check_passes(tmp_path):
    import jobrun
    (tmp_path / "dfm.txt").write_text("DFM: S: OK\n  WARN   Profile1: the cutter runs past the stock edge (clamps?); tabs there hold on to nothing\n  info  x\n")
    assert jobrun.dfm_warnings(tmp_path) == ["Profile1: the cutter runs past the stock edge (clamps?); tabs there hold on to nothing"]


def test_a_fault_in_a_route_is_answered_not_dropped(tmp_path, monkeypatch):
    """It used to drop the line, which the assistant read as 'cannot reach OtterCNC'."""
    from studioapi import draft as D
    with sim_app_server(tmp_path) as (port, app):
        def boom(*a, **k):
            raise ImportError("half an update")
        monkeypatch.setattr(D, "apply", boom)
        app.studioapi.no_machine = lambda: None
        code, d = req(port, "POST", "/api/jobs/p/draft", {"new": True, "draft": {"thickness": 6}}, agent=AGENT)
        assert code == 500 and "half an update" in d["error"] and "Report a problem" in d["error"]


def test_a_controller_refusal_in_a_studio_route_is_its_words_not_a_fault(tmp_path, monkeypatch):
    from grbl import GrblError
    from studioapi import draft as D
    with sim_app_server(tmp_path) as (port, app):
        def refuse(*a, **k):
            raise GrblError("ALARM:1")
        monkeypatch.setattr(D, "apply", refuse)
        app.studioapi.no_machine = lambda: None
        code, d = req(port, "POST", "/api/jobs/p/draft", {"new": True, "draft": {"thickness": 6}}, agent=AGENT)
        assert code == 409 and d["error"] == "ALARM:1"


def test_measuring_works_on_a_simulator_nobody_added(tmp_path, monkeypatch):
    from agentapi.testing import sim_app_server as srv
    with srv(tmp_path) as (port, app):
        monkeypatch.setattr(type(app.studioapi), "sim", True)
        assert not (req(port, "GET", "/api/studio/settings", agent=AGENT)[1].get("machines"))
        req(port, "GET", "/api/learn/catalog", agent=AGENT)
        assert req(port, "GET", "/api/studio/settings", agent=AGENT)[1].get("machines")


def test_connecting_a_simulator_nobody_added_opens_control(tmp_path, monkeypatch):
    with sim_app_server(tmp_path) as (port, app):
        monkeypatch.setattr(type(app.studioapi), "sim", True)
        assert req(port, "POST", "/api/connect", {}, agent=AGENT)[0] == 200
        assert req(port, "GET", "/api/studio/settings", agent=AGENT)[1].get("machines")


def test_plan_job_uses_only_the_cutters_the_person_has(tmp_path):
    """"I only have a 1/4 inch": the plan could not be told, so it planned with cutters they do not own."""
    from mcp.server.mcpserver.exceptions import ToolError
    with sim_app_server(tmp_path) as (port, app):
        from studioapi import settings as S
        S.update(app, {"machines": [{"id": "shapeoko-4xl", "name": "Shapeoko", "connection": {"kind": "profile-only"}}]})
        d = {"thickness": 6, "material": "mdf", "outline": {"rect": [60, 40]}}
        assert req(port, "POST", "/api/jobs/c1/draft", {"draft": d, "new": True}, agent=AGENT)[0] == 200
        m = build(Client(f"http://localhost:{port}"))
        with pytest.raises(ToolError, match="not in the tool library: 9999"):
            asyncio.run(m.call_tool("studio_plan_job", {"job": "c1", "cutters": ["9999"]}))
        asyncio.run(m.call_tool("studio_plan_job", {"job": "c1", "cutters": ["102"]}))
        doc = req(port, "GET", "/api/cam/docs/c1", agent=AGENT)[1]["doc"]
        assert doc["job"]["plan"], "the plan is recorded"
        from intent import api
        used = {str(c["tool"]) for c in api.kept_plan(app, doc["job"]["plan"]["plan_id"])["choices"].values()}
        assert used == {"102"}
