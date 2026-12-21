"""The simulated Haas NGC: MDC replies in Haas's documented formats, an MTConnect agent shaped like
the captured VF-4 one, a program that runs with a spindle load that answers the cut, and replay
of a recorded capture. Servers bind port 0 (any free port): never 8765."""
from __future__ import annotations

import json
import socket
import urllib.request
import xml.etree.ElementTree as ET

import pytest

from controllers import haas_proto as HP
from controllers.haas_model import HaasMachine, ProgramError, read_program
from controllers.haas_sim import CAPTURE_FORMAT, HaasSim, demo_program, mdc_reply

NS = {"m": "urn:mtconnect.org:MTConnectStreams:1.2"}


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def sim():
    s = HaasSim(HaasMachine(clock=Clock()), mtc_port=0, mdc_port=0)
    yield s
    s.close()


def ask(port: int, *qs: str) -> list[bytes]:
    with socket.create_connection(("127.0.0.1", port), timeout=3) as c:
        f = c.makefile("rb")
        out = []
        for q in qs:
            c.sendall(q.encode() + b"\r\n")
            out.append(f.readline())
        return out


def test_identity_replies_follow_the_manual(sim):
    r = ask(sim.mdc_port, "?Q100", "?Q101", "?Q102", "?Q104", "?Q105")
    assert r == [b">SERIAL NUMBER, 1234567\r\n", b">SOFTWARE, VER 100.24.000.1012\r\n", b">MODEL, VF2D\r\n",
                 b">MODE, MEM\r\n", b">?, ?Q105\r\n"]


def test_q500_busy_while_running_and_three_in_one_when_idle():
    m = HaasMachine(clock=Clock())
    m.load(*demo_program())
    assert mdc_reply(m, "?Q500") == "PROGRAM, O01234, IDLE, PARTS, 0"
    m.cycle_start()
    m.clock.t += 5
    assert mdc_reply(m, "?Q500") == "STATUS, BUSY"
    m.clock.t += 10_000  # past the end: one part, then the operator's pause
    assert mdc_reply(m, "?Q500") == "PROGRAM, O01234, IDLE, PARTS, 1"
    m.set_alarm(107, "EMERGENCY STOP")
    assert mdc_reply(m, "?Q500").endswith("ALARM ON, PARTS, 1")


def test_q600_reads_offsets_in_the_control_units():
    m = HaasMachine(clock=Clock(), units="inch")
    m.load(*demo_program())
    v = HP.parse_macro(HP.parse(mdc_reply(m, "?Q600 2401")))  # T1 diameter geometry
    assert v == pytest.approx(0.5)  # 12.7 mm tool, reported in inches
    assert HP.parse_macro(HP.parse(mdc_reply(m, "?Q600 20009"))) == 0  # Setting 9: inch (assumed coding)
    g54x = HP.parse_macro(HP.parse(mdc_reply(m, "?Q600 5221")))
    assert g54x == pytest.approx(-381.0 / 25.4)
    assert mdc_reply(m, "?Q600 5221", style="manual").startswith("MACRO, 5221, ")


def test_positions_cannot_be_read_in_motion():
    m = HaasMachine(clock=Clock())
    m.load(*demo_program())
    assert mdc_reply(m, "?Q600 5021") != "?"
    m.cycle_start()
    m.clock.t += 3
    assert mdc_reply(m, "?Q600 5021") == "?"


def test_spindle_load_answers_the_cut():
    m = HaasMachine(clock=Clock(), load_noise_pct=0.0)
    m.load(*demo_program())
    m.cycle_start()
    cutting, air = [], []
    for _ in range(600):
        m.clock.t += 0.1
        st = m.state()
        if st["execution"] != "ACTIVE":
            break
        (cutting if st["cut"] else air).append(st["load_pct"])
    assert cutting and air
    assert min(cutting) > max(air) + 2.0  # a 10 x 5 mm cut in 6061 at 1500 mm/min is ~1 kW


def test_the_program_reader_refuses_what_a_control_would():
    with pytest.raises(ProgramError, match="spindle off"):
        read_program("%\nO00001\nG21\nT1 M06\nG01 X10. F100.\nM30\n%\n")
    with pytest.raises(ProgramError, match="no motion"):
        read_program("%\nO00001\nM30\n%\n")


def test_mtconnect_probe_and_current(sim):
    base = f"http://127.0.0.1:{sim.mtc_port}"
    probe = ET.fromstring(urllib.request.urlopen(base + "/probe").read())
    ids = {e.get("id") for e in probe.iter() if e.tag.endswith("DataItem")}
    assert {"rstat", "ncprog", "xyzact", "sspeed", "m30c1", "aalarms", "g54", "lengthgeo", "diamgeo",
            "linearneglimit", "maxpurchspindlesp"} <= ids
    desc = next(e for e in probe.iter() if e.tag.endswith("Description"))
    assert desc.get("manufacturer") == "Haas" and desc.get("model") == "VF-2"
    cur = ET.fromstring(urllib.request.urlopen(base + "/current").read())
    by = {e.get("dataItemId"): e for e in cur.iter() if e.get("dataItemId")}
    assert by["rstat"].text in ("ACTIVE", "STOPPED")
    assert len(by["xyzact"].text.split(",")) == 3
    assert by["aalarms"].text == "NO ACTIVE ALARMS"
    assert by["linearneglimit"].text.startswith("-762.0,-406.0,-508.0")
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(urllib.request.Request(base + "/current", data=b"x", method="POST"))


def test_alarms_appear_on_mtconnect(sim):
    sim.machine.set_alarm(107, "EMERGENCY STOP")
    cur = urllib.request.urlopen(f"http://127.0.0.1:{sim.mtc_port}/current").read().decode()
    assert '<Alarm alarmNumber="107"' in cur and "<Fault dataItemId=\"mcond\"" in cur


def test_replay_serves_a_capture_byte_for_byte(tmp_path):
    cap = {"format": CAPTURE_FORMAT, "mdc": {"?Q102": ">MODEL, VF2SSYT\r\n"},
           "mtconnect": {"/probe": "<MTConnectDevices>recorded</MTConnectDevices>"}}
    s = HaasSim(HaasMachine(clock=Clock()), mtc_port=0, mdc_port=0, capture=cap)
    try:
        assert ask(s.mdc_port, "?Q102", "?Q100") == [b">MODEL, VF2SSYT\r\n", b">SERIAL NUMBER, 1234567\r\n"]
        assert urllib.request.urlopen(f"http://127.0.0.1:{s.mtc_port}/probe").read() == b"<MTConnectDevices>recorded</MTConnectDevices>"
    finally:
        s.close()
    with pytest.raises(ValueError):
        HaasSim(mtc_port=0, mdc_port=0, capture={"format": "other"})


def test_services_can_be_off_and_8765_is_refused():
    s = HaasSim(HaasMachine(clock=Clock()), mtc_port=0, mdc_port=0, mdc=False)
    try:
        assert s.mdc_port is None and s.mtc_port
    finally:
        s.close()
    with pytest.raises(ValueError, match="8765"):
        HaasSim(mtc_port=8765, mdc_port=0)


def test_two_connections_and_replies_go_to_both(sim):
    a = socket.create_connection(("127.0.0.1", sim.mdc_port), timeout=3)
    b = socket.create_connection(("127.0.0.1", sim.mdc_port), timeout=3)
    try:
        fa, fb = a.makefile("rb"), b.makefile("rb")
        import time
        time.sleep(0.1)
        a.sendall(b"?Q100\r\n")
        assert fa.readline() == fb.readline() == b">SERIAL NUMBER, 1234567\r\n"
        c = socket.create_connection(("127.0.0.1", sim.mdc_port), timeout=3)
        assert b"TOO MANY" in c.makefile("rb").readline()
        c.close()
    finally:
        a.close()
        b.close()


def test_a_write_would_change_the_simulated_control(sim):
    """The simulator takes ?E as a real control does, so the adapter's read-only proof means something."""
    assert ask(sim.mdc_port, "?E100 5.5", "?Q600 100") == [b">!\r\n", b">MACRO, 5.500000\r\n"]
    assert b"?E100 5.5\r\n" in sim.received


def test_capture_format_is_json_serialisable():
    json.dumps({"format": CAPTURE_FORMAT, "mdc": {}, "mtconnect": {}})
