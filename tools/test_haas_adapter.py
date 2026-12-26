"""The read-only Haas adapter against the simulated NGC, and the proof that it cannot write:
every byte it sent in every test here is a read query (MTConnect GET /probe or /current, MDC
?Q100 ?Q101 ?Q102 ?Q104 ?Q500 ?Q600 <var>)."""
from __future__ import annotations

import inspect
import re
import socket

import pytest

from controllers import haas as H
from controllers import haas_proto as HP
from controllers.haas_model import HaasMachine
from controllers.haas_sim import HaasSim

READ_MDC = re.compile(rb"^\?Q(100|101|102|104|500)\r\n$|^\?Q600 \d{1,5}\r\n$")


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


SIMS: list[HaasSim] = []


@pytest.fixture
def sim():
    s = HaasSim(HaasMachine(clock=Clock()), mtc_port=0, mdc_port=0)
    SIMS.append(s)
    yield s
    assert_only_reads(s)
    s.close()


def assert_only_reads(s: HaasSim) -> None:
    for b in s.received:
        assert READ_MDC.match(b), f"the adapter sent {b!r}"
    for method, path in s.http_log:
        assert method == "GET" and path in ("/probe", "/current"), (method, path)


def reader(s: HaasSim, **kw) -> H.HaasReader:
    return H.HaasReader("127.0.0.1", s.mtc_port or 1, s.mdc_port or 1, timeout=1.0, gap_s=0, **kw)


def test_probe_finds_both(sim):
    f = reader(sim).probe()
    assert f.ok and f.mtconnect and f.mdc
    assert f.message("x") == "MTConnect and MDC answer"


def test_identity_tool_table_offsets_travel(sim):
    r = reader(sim)
    ident = r.identity()
    assert ident["model"] == "VF-2" and ident["serial"] == "1234567" and ident["software"].startswith("100.24")
    assert r.units() == "inch"  # cross-checked: MDC G54 X x 25.4 = MTConnect's mm
    tt = r.tool_table()
    assert tt[1]["diameter_mm"] == pytest.approx(12.7) and tt[1]["length_mm"] == pytest.approx(102.5)
    assert r.work_offsets()["G54"][0] == pytest.approx(-381.0)
    assert r.travel_mm() == {"x": 762.0, "y": 406.0, "z": 508.0}
    assert r.max_rpm() == 8100


def test_mdc_only_reads_the_same_things_in_mm(sim):
    s = HaasSim(HaasMachine(clock=Clock()), mtc_port=0, mdc_port=0, mtc=False)
    try:
        r = H.HaasReader("127.0.0.1", 1, s.mdc_port, timeout=1.0, gap_s=0)
        f = r.probe()
        assert f.mdc and not f.mtconnect and "MTConnect" in f.message("ip") and "port 8082" in f.message("ip") and "spindle speed" in f.message("ip")
        assert r.units() == "inch"  # Setting 9
        tt = r.tool_table(count=6)
        assert tt[1]["diameter_mm"] == pytest.approx(12.7, abs=1e-3)
        assert r.work_offsets()["G55"][0] == pytest.approx(-371.0, abs=1e-3)
        snap = r.snapshot()
        assert snap["source"]["position"] == "mdc" and snap["load_pct"] is not None
        assert r.travel_mm() is None
    finally:
        assert_only_reads(s)
        s.close()


def test_snapshot_while_running(sim):
    r = reader(sim)
    sim.machine.clock.t += 7.0  # past the first tool change (Z to the change position + 4.2 s tool-to-tool)
    s = r.snapshot()
    assert s["state"] == "Run" and s["execution"] == "ACTIVE"
    assert s["machine_mm"] and len(s["machine_mm"]) == 3
    assert s["tool"] == 1 and s["rpm"] == 6000 and s["load_pct"] > 0
    assert s["program"].startswith("O01234")
    st = H.HaasController(r).status()
    assert st.state == "Run" and st.fields["Load"]


def test_alarm_shows(sim):
    sim.machine.set_alarm(107, "EMERGENCY STOP")
    s = reader(sim).snapshot()
    assert s["state"] == "Alarm" and s["alarms"][0]["code"] == 107


def test_neither_answers_names_the_settings():
    free = []
    for _ in range(2):
        with socket.socket() as so:
            so.bind(("127.0.0.1", 0))
            free.append(so.getsockname()[1])
    r = H.HaasReader("127.0.0.1", free[0], free[1], timeout=0.5)
    f = r.probe()
    assert not f.ok
    msg = f.message("127.0.0.1")
    assert "Setting 143" in msg and "MTConnect" in msg
    with pytest.raises(H.HaasError, match="Setting 143"):
        r.snapshot()


def test_unreachable_says_check_the_ip():
    f = H.Found(False, False, "timed out", "timed out")
    assert "Check the IP" in f.message("10.0.0.9")


def test_controller_has_no_write_path(sim):
    c = H.HaasController(reader(sim))
    with pytest.raises(H.ReadOnly):
        c.send("G0 X0")
    for name in ("feed_hold", "cycle_start", "reset"):
        with pytest.raises(H.ReadOnly):
            c.realtime(name)
    with pytest.raises(H.ReadOnly):
        c.hold()
    assert c.caps.extras["read_only"] and not c.caps.jog and not c.caps.spindle


def test_the_wire_refuses_anything_but_reads(sim):
    m = H._Mdc("127.0.0.1", sim.mdc_port, 1.0)
    m._connect()
    for bad in (b"?E100 1\r\n", b"?Q201\r\n", b"?Q600 1\r\n?E1 2\r\n", b"?q100\r\n", b"G0 X0\r\n", b"?Q600 -1\r\n"):
        with pytest.raises(H.ReadOnly):
            m._wire(bad)
    m.close()
    for q, var in ((201, None), (600, None), (100, 5), (999, None)):
        with pytest.raises(HP.MdcError):
            HP.query(q, var)
    with pytest.raises(H.ReadOnly):
        H._http_get("127.0.0.1", sim.mtc_port, "/asset", 1.0)


def test_only_two_functions_put_bytes_on_the_wire():
    """Source check: the adapter calls sendall in _wire only, and http request in _http_get only."""
    src = inspect.getsource(H)
    assert src.count(".sendall(") == 1 and "def _wire" in src
    assert src.count(".request(") == 1 and 'c.request("GET"' in src
    assert "?E" not in src.replace('never ?E', '').replace("(never ?E", "")


def test_replies_in_the_manual_style_and_classic_framing_parse():
    for style in ("ngc", "manual"):
        s = HaasSim(HaasMachine(clock=Clock()), mtc_port=0, mdc_port=0, mtc=False, mdc_style=style,
                    classic=style == "manual")
        try:
            r = H.HaasReader("127.0.0.1", 1, s.mdc_port, timeout=1.0, gap_s=0)
            r.probe()
            assert r.tool_table(count=2)[2]["diameter_mm"] == pytest.approx(6.35, abs=1e-3)
            assert r.identity()["model"] == "VF2D"
        finally:
            assert_only_reads(s)
            s.close()


def test_capture_then_replay(tmp_path, sim):
    data = H.capture("127.0.0.1", sim.mtc_port, sim.mdc_port)
    assert data["mdc"]["?Q100"] == ">SERIAL NUMBER, 1234567\r\n" and "/probe" in data["mtconnect"]
    data["mdc"]["?Q102"] = ">MODEL, VF2SSYT\r\n"  # as if from John's machine
    s2 = HaasSim(HaasMachine(clock=Clock()), mtc_port=0, mdc_port=0, mtc=False, capture=data)
    try:
        r = H.HaasReader("127.0.0.1", 1, s2.mdc_port, timeout=1.0, gap_s=0)
        r.probe()
        assert r.identity()["model"] == "VF2SSYT"
    finally:
        assert_only_reads(s2)
        s2.close()


def test_parsers_accept_documented_and_captured_variants():
    P = HP.parse
    assert HP.parse_software(P(HP.unframe(b">Q101 SOFTWARE, VER 100.16.000.1041\r\n"))) == "100.16.000.1041"
    assert HP.parse_software(P("SOFTWARE VERSION, 100.17.000.2037")) == "100.17.000.2037"
    assert HP.parse_mode(P("MODE, (MEM)")) == HP.parse_mode(P("MODE, MEM")) == "MEM"
    assert HP.parse_status(P("STATUS BUSY")) == {"status": "BUSY"}
    assert HP.parse_status(P("STATUS, BUSY")) == {"status": "BUSY"}
    assert HP.parse_status(P("PROGRAM, , IDLE, PARTS, 380")) == {"program": "", "status": "IDLE", "parts": 380}
    assert HP.parse_macro(P(HP.unframe(b">Q600 801 MACRO, 801, 333.339996\r\n"))) == pytest.approx(333.339996)
    assert HP.parse_macro(P("MACRO, 24.323")) == pytest.approx(24.323)
    assert HP.parse_macro(P("?")) is None
    assert HP.unframe(b"\x02MODEL, VF2\x17\r\n") == "MODEL, VF2"


def test_messages_say_what_is_wrong():
    refused = "[Errno 61] Connection refused"
    f = H.Found(False, False, refused, refused)
    assert "Setting 143" in f.message("10.0.0.5")  # a new address with closed ports: the settings
    # a machine already added that goes quiet is off or off the network, not a setting to change
    quiet = H.Found(False, False, "timed out", "timed out").message("10.0.0.5", known=True)
    assert "not answering" in quiet and "Setting 143" not in quiet and "keeps trying" in quiet
    assert "keeps trying" in f.message("10.0.0.5", known=True)
    dns = "[Errno 8] nodename nor servname provided, or not known"
    bad = H.Found(False, False, dns, dns).message("hello")
    assert "not an address" in bad and "Setting 143" not in bad
    assert ";" not in f.message("x") and f.message("x").endswith(".")
