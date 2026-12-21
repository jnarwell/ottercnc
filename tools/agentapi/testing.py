"""Test helpers: an in-process gserve on a simulated machine (SimBench, port 0), and an
HTTP helper that can speak as the UI (no agent header) or as an agent. No hardware."""
from __future__ import annotations

import http.client
import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path

AGENT = "pytest-agent"


def job_text(n: int = 6, z_cut: float = -0.5) -> str:
    out = ["(agentapi test job)", "G21 G90 G17 G94", "G1 X0 Y0 Z3 F2000", f"G1 Z{z_cut} F500"]
    for i in range(n):
        out.append(f"G1 X{4.0 if i % 2 else 0.0:.3f} Y{float(i):.3f} F1200")
    out += ["G1 Z3 F500", "M2"]
    return "\n".join(out) + "\n"


def write_job(root: Path, name: str = "tiny", ok: bool = True) -> str:
    d = root / "2026-12-18" / name
    d.mkdir(parents=True)
    (d / "job.nc").write_text(job_text())
    (d / "dfm.txt").write_text(f"DFM: {name}: {'OK' if ok else 'NOT OK'}\n")
    (d / "job.json").write_text(json.dumps({"dfm_ok": ok}))
    (d / "preview.svg.png").write_bytes(b"\x89PNG fake")
    return f"2026-12-18/{name}"


@contextmanager
def sim_app_server(tmp_path: Path):
    """(port, app) of a gserve App on SimBench, served on an ephemeral port."""
    import gserve
    from service import MachineService
    from sim import SimBench

    bench = SimBench(realistic=True)
    svc = MachineService(lambda: bench.grbl, tmp_path / "runroot", watchdog_period=0.05)
    (tmp_path / "runroot").mkdir()
    (tmp_path / "runs").mkdir()
    (tmp_path / "twin").mkdir()
    (tmp_path / "twin" / "index.html").write_text("<html>twin</html>")
    pos = tmp_path / "positions.json"
    pos.write_text(json.dumps({"frame": "MPos", "positions": []}))
    write_job(tmp_path / "jobs")
    app = gserve.App(svc, bench.feed, tmp_path / "runs", record=False, cal_path=None,
                     jobs_root=tmp_path / "jobs", positions_path=pos, twin_dir=tmp_path / "twin")
    app.data_root = tmp_path  # Studio settings for this test server: the AI assistant on, no token
    app.cam_docs_root = tmp_path / "cam-docs"  # job documents and guide logs stay out of the repo
    (tmp_path / "studio").mkdir(exist_ok=True)
    (tmp_path / "studio" / "settings.json").write_text(json.dumps(
        {"assistant": {"enabled": True, "require_token": False}}))
    srv = gserve.serve(app, port=0)
    port = srv.server_address[1]
    gserve.ALLOWED_HOSTS.add(f"localhost:{port}")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield port, app
    finally:
        srv.shutdown()
        if app.jobs.running():
            app.jobs.abort("test teardown")
        if svc.link:
            svc.disconnect()


def req(port: int, method: str, path: str, body=None, agent: str | None = None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    h = {"Host": f"localhost:{port}"}
    if agent:
        h["X-Studio-Agent"] = agent
    data = None
    if body is not None:
        data, h["Content-Type"] = json.dumps(body), "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw


def wait_for(cond, timeout: float = 20.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def ready_machine(port: int, app, zero: tuple = (-400.0, -150.0, -20.0)) -> None:
    """Connected, homed (by the UI path: no agent header), work zero set, test job loaded."""
    assert req(port, "POST", "/api/connect", {})[0] == 200
    assert req(port, "POST", "/api/home", {})[0] == 200
    code, out = req(port, "POST", "/api/workzero/set", {"axes": "xyz", "mpos": list(zero)})
    assert code == 200, out
    code, out = req(port, "POST", "/api/job/load", {"id": "2026-12-18/tiny"})
    assert code == 200, out
