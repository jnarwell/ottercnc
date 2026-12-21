"""Audit 2 C3: an uncalibrated machine air- and real-cuts a Studio job whose job.json asks for
lost-motion compensation: compensation goes off with a stated reason, never forced on."""
from __future__ import annotations

import json

import pytest

from jobrun import JobRefused, JobRunner
from test_jobrun import finished, home_and_zero, job_text, make_svc, wait_for, zigzag
from grbl import FakeGrbl


@pytest.fixture
def svc(tmp_path):
    s = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    yield s
    if s.link:
        s.disconnect()


def studio_job(root, name="studio"):
    d = root / "2026-12-20" / name
    d.mkdir(parents=True)
    (d / "job.nc").write_text(job_text(zigzag(6)))
    (d / "dfm.txt").write_text(f"DFM: {name}: OK\n")
    (d / "job.json").write_text(json.dumps({"dfm_ok": True, "comp": True}))
    (d / "preview.svg.png").write_bytes(b"\x89PNG fake")
    return f"2026-12-20/{name}"


def test_c3_status_says_comp_off_and_why(svc, tmp_path):
    r = JobRunner(svc, tmp_path / "jobs", comp_path=tmp_path / "calibration" / "comp.json")
    r.load(studio_job(tmp_path / "jobs"))
    c = r.status()["comp"]
    assert c["available"] is False
    assert c["job_wants"] is True and c["job_default"] is False  # the effective default is off
    assert "Errno" not in c["error"] and "/" not in c["error"]  # no raw OS error or path
    assert "lost-motion" in c["off_reason"]


@pytest.mark.parametrize("mode", ["air", "real"])
def test_c3_job_default_runs_uncompensated(svc, tmp_path, mode):
    r = JobRunner(svc, tmp_path / "jobs", comp_path=tmp_path / "calibration" / "comp.json")
    r.load(studio_job(tmp_path / "jobs"))
    home_and_zero(svc)
    r.start(mode, confirm=True)
    assert wait_for(lambda: finished(r))
    assert r.prog["state"] == "done", r.prog
    assert r.prog["comp"] == {} and "lost-motion" in r.prog["comp_off"]


def test_c3_explicit_comp_still_refused_honestly(svc, tmp_path):
    r = JobRunner(svc, tmp_path / "jobs", comp_path=tmp_path / "calibration" / "comp.json")
    r.load(studio_job(tmp_path / "jobs"))
    home_and_zero(svc)
    with pytest.raises(JobRefused) as e:
        r.start("air", comp=True)
    assert "Errno" not in str(e.value)
