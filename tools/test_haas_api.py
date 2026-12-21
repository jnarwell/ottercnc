"""/api/haas/*: add a Haas by IP (learn on connect), save a job's program for the machine, and
the DNC gate (off by default; refuses while off; only a person turns it on)."""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cam import gcode
from cam.tools import RAPID_XY, RAPID_Z
from controllers import haas_api as A
from controllers.haas_model import HaasMachine
from controllers.haas_sim import HaasSim
from learn import profile as P


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    sim = HaasSim(HaasMachine(), mtc_port=0, mdc_port=0)
    app = SimpleNamespace(machines_root=tmp_path / "machines", jobs=SimpleNamespace(root=str(tmp_path / "jobs")),
                          haas_sim=sim)
    yield app, sim, tmp_path
    for w in A.watches(app).values():
        w.close()
    sim.close()


def call(app, method, path, body=None, agent=None):
    return A.handle(app, method, path, {}, body or {}, agent)


def _add(app, sim):
    code, out = call(app, "POST", "/api/haas/add", {"host": "127.0.0.1", "mtc_port": sim.mtc_port, "mdc_port": sim.mdc_port})
    assert code == 200, out
    return out


def _job(tmp: Path) -> str:
    d = tmp / "jobs" / "2026-12-21" / "plate" / "plate-201"
    d.mkdir(parents=True)
    moves = [(5, 5, 3, RAPID_XY), (5, 5, -1, 150), (25, 5, -1, 600), (25, 25, -1, 600), (25, 25, 3, RAPID_Z)]
    (d / "job.nc").write_text(gcode.write("plate-201", moves, []))
    (d / "job.json").write_text(json.dumps({"tool": "201", "stock": {"material": "6061"}}))
    ex = [{"kind": "air", "rpm": 8000}, {"kind": "ramp", "rpm": 8000},
          {"kind": "cut", "rpm": 8000, "ap_mm": 1, "ae": 1.0, "feed": 600}, {"kind": "cut", "rpm": 8000, "ap_mm": 1, "ae": 1.0, "feed": 600},
          {"kind": "lift", "rpm": 8000}]
    (d / "explain.json").write_text(json.dumps({"segments": ex}))
    return "2026-12-21/plate/plate-201"


def test_probe_reports_and_names_settings(env):
    app, sim, _ = env
    code, out = call(app, "POST", "/api/haas/probe", {"host": "127.0.0.1", "mtc_port": sim.mtc_port, "mdc_port": sim.mdc_port})
    assert code == 200 and out["ok"] and out["identity"]["model"] == "VF-2"
    code, out = call(app, "POST", "/api/haas/probe", {"host": "127.0.0.1", "mtc_port": 9, "mdc_port": 9, "timeout": 0.5})
    assert code == 200 and not out["ok"] and "Setting 143" in out["message"]


def test_add_learns_on_connect_and_remembers(env):
    app, sim, tmp = env
    assert call(app, "POST", "/api/haas/add", {"host": "127.0.0.1"}, agent="bot")[0] == 403
    out = _add(app, sim)
    mid = out["machine"]
    assert mid == "haas-vf-2" and out["units"] == "inch" and out["tools"] == 6
    prof = P.load_profile(mid, app.machines_root)
    assert prof["kind"] == "mill" and prof["params"]["spindle_max_rpm"]["value"] == 8100
    assert (app.machines_root / mid / "control.json").exists()
    link = json.loads((app.machines_root / mid / "haas.json").read_text())
    assert link["dnc_enabled"] is False
    st = json.loads((tmp / "settings.json").read_text())
    assert st["machines"][0]["connection"] == {"kind": "haas", "host": "127.0.0.1"}
    assert (app.machines_root / mid / "programs" / "O01234.cut.json").exists()  # the simulator's program


def test_adding_the_same_haas_again_reuses_its_machine(env):
    app, sim, tmp = env
    first = _add(app, sim)["machine"]
    again = _add(app, sim)
    assert again["machine"] == first
    assert [m["id"] for m in P.list_machines(app.machines_root) if m["id"].startswith("haas")] == [first]
    st = json.loads((tmp / "settings.json").read_text())
    assert [m["id"] for m in st["machines"]].count(first) == 1


def test_status_watches(env):
    app, sim, _ = env
    mid = _add(app, sim)["machine"]
    call(app, "GET", f"/api/haas/{mid}/status")
    for _ in range(40):
        code, st = call(app, "GET", f"/api/haas/{mid}/status")
        if st["snapshot"]:
            break
        time.sleep(0.1)
    assert st["snapshot"]["state"] in ("Run", "Idle") and st["read_only"] and st["dnc_enabled"] is False


def test_save_for_the_machine(env):
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    job = _job(tmp)
    usb = tmp / "usb"
    usb.mkdir()
    code, pv = call(app, "POST", f"/api/haas/{mid}/preview", {"job_id": job})
    assert code == 200 and pv["filename"] == "O01001.nc" and pv["units"] == "inch"
    assert pv["tools"][0]["number"] == 2  # 6.35 mm: T2 in the control's tool table
    assert "T2 M06" in pv["text"] and "G43 H02" in pv["text"] and "G20" in pv["text"]
    assert call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb)}, agent="bot")[0] == 403
    code, out = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb)})
    assert code == 200, out
    assert (usb / "O01001.nc").read_bytes().startswith(b"%\r\nO01001")
    assert out["cut_moves"] == 2 and (app.machines_root / mid / "programs" / "O01001.cut.json").exists()
    code, again = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb)})
    assert code == 200 and again["filename"] == "O01002.nc"  # the next number
    code, err = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb), "number": 1001})
    assert code == 409 and "already there" in err["error"]
    code, err = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(tmp / "nope")})
    assert code == 409 and "folder not found" in err["error"]
    code, err = call(app, "POST", f"/api/haas/{mid}/save", {"job_id": job, "folder": str(usb), "rpm": {"201": 9000}})
    assert code == 409 and "over this machine" in err["error"]


def test_streaming_is_off_and_refuses(env):
    app, sim, tmp = env
    mid = _add(app, sim)["machine"]
    job = _job(tmp)
    code, err = call(app, "POST", f"/api/haas/{mid}/stream", {"job_id": job})
    assert code == 409 and err["code"] == "dnc_off"
    assert call(app, "POST", f"/api/haas/{mid}/dnc", {"enabled": True}, agent="bot")[0] == 403
    assert call(app, "POST", f"/api/haas/{mid}/stream", {"job_id": job}, agent="bot")[0] == 403
    assert call(app, "POST", f"/api/haas/{mid}/dnc", {"enabled": "yes"})[0] == 400
    code, out = call(app, "POST", f"/api/haas/{mid}/dnc", {"enabled": True})
    assert code == 200 and out["dnc_enabled"] is True
    code, err = call(app, "POST", f"/api/haas/{mid}/stream", {"job_id": job})
    assert code == 409 and "no DNC connection" in err["error"]  # on, but nothing is wired in this build
    assert any(h["evidence"].get("event") == "DNC setting" for h in P.read_history(mid, app.machines_root))


def test_unknown_machine(env):
    app, _, _ = env
    code, err = call(app, "POST", "/api/haas/nope/save", {"job_id": "x"})
    assert code == 409 and "not a Haas" in err["error"]
