"""Audit 2 A6 / C5: imported CAM output becomes an explicit, previewed transform (never a silent
refusal, never a spindle word, G10, G92 or $ setting at the controller); approving it is the
reviewed_by path."""
from __future__ import annotations

import math
import re

import pytest

from cam import gcode
from jobrun import translate
from studioapi import gcode_transform as T

BOX = {"X": (-860.0, -1.0), "Y": (-319.2, -1.0), "Z": (-90.0, -1.0)}
ZERO = {"X": -400.0, "Y": -200.0, "Z": -60.0}
RATES = (10000.0, 10000.0, 1000.0)

FUSION = """%
(fusion style)
G90 G94
G17
G21
G28 G91 Z0
G90
T2 M6
S18000 M3
G54
G0 X10 Y10
G0 Z5
G1 Z-1 F300
G1 X20 S10000
G1 Y20
M5
G28 G91 X0 Y0
M30
%
"""


def kinds(t):
    return [c["kind"] for c in t.changes]


def test_spindle_tool_and_home_become_pauses_and_g53():
    t = T.transform(FUSION, BOX)
    assert not t.refused
    out = t.text
    assert not re.search(r"\bM0?[345]\b|\bS\d|\bT\d|\bM0?6\b|G28|G30|G10|G92", out.upper().replace("M30", ""))
    assert "set the spindle to 18000 rpm by hand" in out
    assert "set the spindle to 10000 rpm by hand" in out
    assert "change to tool 2" in out
    assert "G53 G0 Z-1" in out and "G53 G0 X-1 Y-1" in out
    lines = [c["line"] for c in t.changes]
    assert lines == sorted(lines) and {"spindle", "tool", "home"} <= set(kinds(t))
    for c in t.changes:  # every transformed line is shown with what it becomes and why
        assert c["before"] and isinstance(c["after"], list) and c["why"]
    gcode.parse(T.runnable(out))  # the runner's own parser accepts the result


def test_home_refused_unless_homed():
    t = T.transform(FUSION, None)
    assert [r["line"] for r in t.refused] == [6, 17]
    assert all("home" in r["why"] for r in t.refused)


def test_inch_program_converted_exactly():
    t = T.transform("G20 G90\nG0 Z0.2\nG1 X1.0625 Y-0.3 F12.5\nG2 X2 Y0 I0.5 J0.15\nG21\nG1 X3\n", BOX)
    assert t.text.splitlines()[0].startswith("G21")
    assert "X26.9875" in t.text and "Y-7.62" in t.text and "F317.5" in t.text and "I12.7" in t.text
    assert "Z5.08" in t.text
    assert "G1 X3" in t.text  # after G21 the program is mm again: untouched
    assert set(kinds(t)) == {"units"}


@pytest.mark.parametrize("line", ["G10 L2 P1 X0", "G92 X0", "$110=5000", "G28.1", "G30.1"])
def test_controller_writes_are_refused_not_transformed(line):
    t = T.transform(f"G21\n{line}\nG0 X1 Z1\n", BOX)
    assert t.refused and t.refused[0]["line"] == 2


def test_unchanged_file_has_no_changes():
    t = T.transform("G21 G90\nG0 Z5\nG0 X1 Y1\nG1 Z-0.5 F100\nM2\n", BOX)
    assert t.changes == () and t.refused == ()


def test_parse_g53_and_unknown_work_axes():
    segs = gcode.parse("G21\nG0 Z5\nG0 X1 Y1\nG53 G0 Z-1\nG0 X5 Y5\nG0 Z2\n")
    m = [s for s in segs if s.machine]
    assert len(m) == 1 and m[0].z == -1 and math.isnan(m[0].x)
    after = segs[segs.index(m[0]) + 1]
    assert (after.x, after.y) == (5, 5) and math.isnan(after.z)  # Z stays where G53 put it
    with pytest.raises(gcode.GcodeRefused):
        gcode.parse("G21\nG0 Z5\nG0 X1 Y1\nG53 G0 Z-1\nG91 G0 Z-2\n")


def test_translate_g53_is_machine_and_keeps_z_high():
    segs = gcode.parse("G21\nG0 Z5\nG0 X1 Y1\nG1 Z-1 F300\nG53 G0 Z-1\nG0 X5 Y5\nG0 Z2\n")
    p = translate(segs, ZERO, None, None, rates=RATES)
    tg = [s.target for s in p.steps if s.kind == "move"]
    i = next(k for k, t in enumerate(tg) if abs(t[2] - -1.0) < 1e-6)
    assert tg[i][:2] == pytest.approx((ZERO["X"] + 1, ZERO["Y"] + 1))  # straight up in machine Z
    assert tg[i + 1] == pytest.approx((ZERO["X"] + 5, ZERO["Y"] + 5, -1.0))  # sideways at the top
    pa = translate(segs, ZERO, None, 10.0, rates=RATES)  # an air cut never lifts a G53 move
    assert max(s.target[2] for s in pa.steps if s.kind == "move") == pytest.approx(-1.0)


# ---------------------------------------------------------------- the import API (A6 + C5)
import json  # noqa: E402

from agentapi.testing import req, sim_app_server  # noqa: E402


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    with sim_app_server(tmp_path) as (port, app):
        yield port, app


def _agent(port, path, body):
    import urllib.request
    r = urllib.request.Request(f"http://localhost:{port}{path}", method="POST", data=json.dumps(body).encode(),
                               headers={"X-Studio-Agent": "bot", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_preview_lists_every_change_and_refuses_home_unhomed(server):
    port, app = server
    app.svc.box = None
    code, p = req(port, "POST", "/api/studio/gcode/preview", {"name": "f.nc", "text": FUSION})
    assert code == 200 and p["needs_approval"] and not p["runnable"]
    assert [r["line"] for r in p["refused"]] == [6, 17]
    app.svc.box = dict(BOX)
    code, p = req(port, "POST", "/api/studio/gcode/preview", {"name": "f.nc", "text": FUSION})
    assert code == 200 and p["runnable"] and p["refused"] == [] and len(p["changes"]) >= 6
    assert p["source_sha256"] and p["error"] is None


def test_transform_needs_approval_then_is_reviewed(server):
    port, app = server
    app.svc.box = dict(BOX)
    code, e = req(port, "POST", "/api/studio/gcode", {"name": "f.nc", "text": FUSION})
    assert code == 409 and e["needs_approval"] and e["changes"]  # the preview comes back with the refusal
    code, e = req(port, "POST", "/api/studio/gcode", {"name": "f.nc", "text": FUSION,
                                                      "approved_by": "Jamie", "source_sha256": "0" * 64})
    assert code == 409 and "changed" in e["error"]
    code, e = _agent(port, "/api/studio/gcode", {"name": "f.nc", "text": FUSION, "approved_by": "bot",
                                                  "source_sha256": e.get("source_sha256", "")})
    assert code == 403
    sha = T.transform(FUSION, BOX).source_sha256
    code, r = req(port, "POST", "/api/studio/gcode", {"name": "f.nc", "text": FUSION,
                                                      "approved_by": "Jamie", "source_sha256": sha})
    assert code == 200 and r["dfm_ok"] and r["transform"]["approved_by"] == "Jamie"
    from pathlib import Path
    d = Path(r["dir"])
    meta = json.loads((d / "job.json").read_text())
    assert meta["reviewed_by"] == "Jamie" and meta["transform"]["approved_at"]
    assert meta["transform"]["source_sha256"] == sha and meta["transform"]["changes"] == len(r["changes"])
    assert (d / "source.nc").read_text() == FUSION
    nc = (d / "job.nc").read_text().upper().replace("M30", "")
    assert not re.search(r"\bM0?[3456]\b|\bS\d|\bT\d|G28|G10|G92", nc)
    assert "DFM" not in (d / "dfm.txt").read_text() or "OK" in (d / "dfm.txt").read_text().splitlines()[0]


def test_plain_file_approved_in_preview_is_real_cut_ready(server):
    """C5: the same approve step (no changes needed) is the reviewed_by path."""
    port, _ = server
    text = "G21 G90\nG0 Z5\nG0 X1 Y1\nG1 Z-0.5 F100\nG1 X5 F300\nG0 Z5\n"
    code, p = req(port, "POST", "/api/studio/gcode/preview", {"name": "q.nc", "text": text})
    assert code == 200 and p["changes"] == [] and not p["needs_approval"] and p["runnable"]
    code, r = req(port, "POST", "/api/studio/gcode", {"name": "q.nc", "text": text, "approved_by": "Jamie",
                                                      "source_sha256": p["source_sha256"]})
    assert code == 200 and r["dfm_ok"]


def test_transformed_fusion_file_runs_air_with_no_spindle_or_offset_words(tmp_path):
    from grbl import FakeGrbl
    from jobrun import JobRunner
    from test_jobrun import finished, home_and_zero, make_svc, wait_for
    svc = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    try:
        home_and_zero(svc)
        t = T.transform(FUSION, svc.box)
        d = tmp_path / "jobs" / "2026-12-20" / "fusion"
        d.mkdir(parents=True)
        (d / "job.nc").write_text(t.text)
        (d / "dfm.txt").write_text("fusion: OK\n")
        (d / "job.json").write_text(json.dumps({"dfm_ok": True}))
        r = JobRunner(svc, tmp_path / "jobs", comp_path=tmp_path / "none.json")
        r.load("2026-12-20/fusion")
        assert len(r.job.pauses) == 4  # tool change, spindle on, speed change, spindle off
        r.start("air")
        pauses = 0
        while pauses < 10 and wait_for(lambda: finished(r) or r.prog.get("state") == "paused", 10):
            if finished(r):
                break
            r.continue_()  # Continue through every pause
            pauses += 1
            wait_for(lambda: r.prog.get("state") != "paused", 5)
        assert pauses == 4
        assert wait_for(lambda: finished(r), 20) and r.prog["state"] == "done", r.prog
        sent = svc.fakes[0].received
        assert not any(re.search(r"G10|G92|G28|G30|M3|M4|M5|M6|\$1|S\d|T\d", x) for x in sent)
        assert any(x.startswith("G53") and x.endswith(f"F{int(x.split('F')[1])}") for x in sent)
    finally:
        svc.disconnect()
