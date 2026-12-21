"""The network side over real sockets: health, pairing, hello/auth, version negotiation,
telemetry subscription, requests, levels, UDP discovery, doctor."""
import json
import socket
import time
import urllib.error
import urllib.request

import pytest

from studio_bridge import PROTOCOL_MAX, VERSION
from studio_bridge.config import Config, Pairing
from studio_bridge.control import Bridge
from studio_bridge.doctor import render, run_checks
from studio_bridge.fake_linuxcnc import FakeLinuxCNC, World
from studio_bridge.server import DISCOVER_MAGIC, BridgeServer
from studio_bridge.wsproto import connect

from test_discovery import CFG


@pytest.fixture
def srv(tmp_path):
    world = World(CFG["sim-mm"])
    world.power_on_and_home()
    mod = FakeLinuxCNC(world)
    cfg = {"max_level": "override", "hal_pins": {}, "telemetry_max_hz": 50, "name": "testbench"}
    s = BridgeServer(Bridge(lambda: mod, config=cfg), cfg, Pairing(str(tmp_path)), host="127.0.0.1", port=0)
    s.start()
    s.mod, s.world = mod, world
    yield s
    s.shutdown()


def http(srv, path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}",
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def pair(srv):
    code = http(srv, "/local/pair-code")[1]["code"]
    st, ans = http(srv, "/pair", {"code": code, "client": "pytest"})
    assert st == 200
    return ans["token"]


def hello(srv, token, **kw):
    ws = connect("127.0.0.1", srv.port)
    ws.send_text(json.dumps({"type": "hello", "protocol": [1], "token": token, "client": "pytest", **kw}))
    return ws, json.loads(ws.recv_text())


def test_health_says_nothing_secret(srv):
    st, h = http(srv, "/health")
    assert st == 200 and h["service"] == "studio-bridge" and h["bridge_version"] == VERSION
    assert h["linuxcnc"]["up"] and h["requires_token"] and "sha256" not in json.dumps(h) and "code" not in h["pairing"]


def test_pairing_wrong_codes_then_lockout(srv):
    http(srv, "/local/pair-code")
    for i in range(4):
        st, ans = http(srv, "/pair", {"code": "000000x", "client": "x"})
        assert st == 403 and "tries left" in ans["error"]
    st, ans = http(srv, "/pair", {"code": "000000x", "client": "x"})
    assert st == 403 and "cancelled" in ans["error"]


def test_hello_auth_version_welcome_and_telemetry(srv):
    ws, msg = hello(srv, "not-a-token")
    assert msg["type"] == "error" and msg["code"] == "auth"
    tok = pair(srv)
    ws = connect("127.0.0.1", srv.port)
    ws.send_text(json.dumps({"type": "hello", "protocol": [PROTOCOL_MAX + 5], "token": tok}))
    m = json.loads(ws.recv_text())
    assert m["code"] == "version" and "Update the older side" in m["message"]
    ws, w = hello(srv, tok, level="full")
    assert w["type"] == "welcome" and w["level"] == "override"  # owner ceiling wins
    assert w["machine"]["kinematics"]["joint_axis"] == ["X", "Y", "Z"]
    ws.send_text(json.dumps({"type": "subscribe", "rate_hz": 40}))
    got = []
    t0 = time.time()
    while len(got) < 5 and time.time() - t0 < 3:
        m = json.loads(ws.recv_text())
        if m["type"] == "telemetry":
            got.append(m)
    assert len(got) == 5 and got[-1]["pos"]["cmd"].keys() == {"X", "Y", "Z"} and got[-1]["level"] == "override"
    ws.send_text(json.dumps({"type": "request", "id": 7, "op": "feed_override", "args": {"value": 0.9}}))
    rep = _reply(ws, 7)
    assert rep["ok"] and srv.world.feedrate == 0.9
    ws.send_text(json.dumps({"type": "request", "id": 8, "op": "mdi", "args": {"line": "G0 X1"}}))
    rep = _reply(ws, 8)
    assert not rep["ok"] and rep["error"]["code"] == "level" and rep["error"]["hint"]
    ws.send_text(json.dumps({"type": "level", "level": "watch"}))
    ws.send_text(json.dumps({"type": "request", "id": 9, "op": "hold", "args": {}}))
    assert _reply(ws, 9)["error"]["code"] == "level"
    ws.close()


def _reply(ws, rid):
    for _ in range(200):
        m = json.loads(ws.recv_text())
        if m.get("type") == "reply" and m.get("id") == rid:
            return m
    raise AssertionError("no reply")


def test_watch_session_never_opens_commands(srv):
    tok = pair(srv)
    ws, w = hello(srv, tok)
    assert w["level"] == "watch"
    ws.send_text(json.dumps({"type": "request", "id": 1, "op": "stop", "args": {}}))
    assert _reply(ws, 1)["error"]["code"] == "level"
    assert srv.mod.command_opened == 0


def test_udp_discovery(srv):
    info = srv.start_discovery(udp_port=0, mdns=False)
    port = srv._udp.getsockname()[1]
    c = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    c.settimeout(2)
    c.sendto(DISCOVER_MAGIC, ("127.0.0.1", port))
    data, _ = c.recvfrom(2048)
    ans = json.loads(data)
    assert ans["service"] == "studio-bridge" and ans["port"] == srv.port and ans["name"] == "testbench"
    assert info["mdns"] is None


def test_doctor_on_the_fake(srv, tmp_path):
    cfg = {"max_level": "watch", "hal_pins": {}}
    checks = run_checks(srv.bridge, cfg, port=srv.port, config_root=str(tmp_path / "cfg"))
    ids = {c["id"]: c for c in checks}
    assert ids["running"]["status"] == "ok" and ids["port"]["status"] == "ok"
    assert "sim" in ids["gui"]["message"] and ids["python"]["status"] == "ok"
    text = render(checks)
    assert "doctor" in text and "kinematics" in text


def test_config_ceiling_round_trip(tmp_path):
    c = Config(str(tmp_path))
    assert c.load()["max_level"] == "watch"
    assert c.update(max_level="override")["max_level"] == "override"
    with pytest.raises(ValueError):
        c.update(max_level="everything")



def test_estop_drops_every_session_to_watch(srv):
    tok = pair(srv)
    ws, w = hello(srv, tok, level="override")
    assert w["level"] == "override"
    ws.send_text(json.dumps({"type": "subscribe", "rate_hz": 40}))
    srv.world.press_estop()
    t0 = time.time()
    while time.time() - t0 < 3:
        m = json.loads(ws.recv_text())
        if m["type"] == "level":
            assert m["level"] == "watch" and m["reason"] == "epoch"
            break
    else:
        raise AssertionError("no level message after E-stop")
