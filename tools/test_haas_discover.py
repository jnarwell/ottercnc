"""Discovery: the app reads model, serial, software, control generation and options from the
Haas itself; raw replies are captured automatically (connect, first running program) and marked
for the telemetry upload; every parser reads each format variant we assumed and says which one
matched. The read-only proof (every byte a read query) runs on every simulator here too."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from controllers import haas as H
from controllers import haas_api as A
from controllers import haas_capture as HC
from controllers import haas_discover as D
from controllers import haas_mtc as M
from controllers import haas_proto as HP
from controllers.haas_model import HaasMachine, MachineSpec
from controllers.haas_sim import HaasSim
from learn import haas_learn as HL
from test_haas_adapter import Clock, assert_only_reads


@pytest.fixture
def sim():
    s = HaasSim(HaasMachine(clock=Clock()), mtc_port=0, mdc_port=0)
    yield s
    assert_only_reads(s)
    s.close()


def _reader(s: HaasSim) -> H.HaasReader:
    return H.HaasReader("127.0.0.1", s.mtc_port or 1, s.mdc_port or 1, timeout=1.0, gap_s=0)


# ---------------------------------------------------------------- discovery on connect
def test_discovery_reads_identity_generation_options_and_items(sim):
    d = _reader(sim).discover()
    ident = d["identity"]
    assert (ident["model"], ident["serial"], ident["software"]) == ("VF-2", "1234567", "100.24.000.1012")
    assert ident["source"]["model"].startswith("mtconnect Description@model")
    assert ident["seen"]["model"]["mdc Q102"] == "VF2D"  # both answers kept
    assert ident["generation"] == "NGC" and d["generation"]["evidence"] and not d["generation"]["conflict"]
    assert d["options"]["MaxPurchSpindleSpeed"] == "8100" and d["options"]["RigidTapping"] == "ON"
    ids = {i["id"] for i in d["data_items"]}
    assert {"xyzact", "rstat", "maxpurchspindlesp"} <= ids
    f = d["formats"]
    assert f["mdc"]["?Q100"] == {"framing": "ngc", "variant": "label, value", "ok": True}
    assert f["mdc"]["?Q101"]["variant"] == "SOFTWARE, VER"
    assert f["mtconnect"]["/probe"]["model"] == "Description@model" and f["mtconnect"]["/probe"]["sender"] == "NGC"
    assert f["mtconnect"]["/current"]["position"] == "id xyzact" and f["mtconnect"]["/current"]["position_list"] == "comma"
    assert d["raw"]["mdc"]["?Q100"] == ">SERIAL NUMBER, 1234567\r\n" and "<MTConnectDevices" in d["raw"]["mtconnect"]["/probe"]


def test_classic_control_is_recognised_from_mdc_alone():
    s = HaasSim(HaasMachine(MachineSpec(software="M18.24A"), clock=Clock()), mtc_port=0, mdc_port=0,
                mtc=False, mdc_style="manual", classic=True)
    try:
        d = _reader(s).discover()
        assert d["identity"]["software"] == "M18.24A" and d["identity"]["model"] == "VF2D"
        assert d["generation"]["generation"] == "classic" and len(d["generation"]["evidence"]) == 2
        assert d["formats"]["mdc"]["?Q104"]["variant"] == "label, value (parenthesised)"
        assert d["formats"]["mdc"]["?Q100"]["framing"] == "classic"
    finally:
        assert_only_reads(s)
        s.close()


def test_generation_evidence_rules():
    assert D.generation([], "", "", False)["generation"] == "unknown"
    assert D.generation([], "", "", True)["generation"] == "NGC"  # weak: an agent answers
    g = D.generation(["classic"], "100.20.000.1110", "", False)
    assert g["generation"] == "unknown" and g["conflict"]


# ---------------------------------------------------------------- tolerant MDC parsing
@pytest.mark.parametrize("raw,value,variant", [
    (b">SERIAL NUMBER, 1234567\r\n", "1234567", "label, value"),
    (b">SERIAL NUMBER 1234567\r\n", "1234567", "label value"),
    (b">S/N, 3089441\r\n", "3089441", "label, value"),
    (b">1234567\r\n", "1234567", "value only"),
    (b"\x02SERIAL NUMBER, 1234567\x17\r\n", "1234567", "label, value"),
])
def test_serial_variants(raw, value, variant):
    p = HP.parse_serial_v(HP.parse(HP.unframe(raw)))
    assert (p.value, p.variant) == (value, variant)


@pytest.mark.parametrize("payload,value,variant", [
    ("SOFTWARE, VER 100.16.000.1041", "100.16.000.1041", "SOFTWARE, VER"),
    ("SOFTWARE VERSION, 100.17.000.2037", "100.17.000.2037", "SOFTWARE VERSION, value"),
    ("SOFTWARE, VER M18.24A", "M18.24A", "SOFTWARE, VER"),
    ("SOFTWARE, REL-100.20.000.1110", "100.20.000.1110", "SOFTWARE, value"),
    ("SOFTWARE VERSION 100.22.000.1000", "100.22.000.1000", "SOFTWARE VERSION, value"),
])
def test_software_variants(payload, value, variant):
    p = HP.parse_software_v(HP.parse(payload))
    assert (p.value, p.variant) == (value, variant)


def test_model_mode_status_macro_variants():
    P = HP.parse
    assert HP.parse_model_v(P("MODEL, VF2D")).variant == "label, value"
    assert HP.parse_model_v(P("MODEL VF-2SS")).value == "VF-2SS"
    assert HP.parse_model_v(P("?, ?Q102")).variant is None
    assert HP.parse_status_v(P("PROGRAM, O00110, IDLE")).value == {"program": "O00110", "status": "IDLE", "parts": None}
    assert HP.parse_status_v(P("STATUS BUSY")).variant == "STATUS word"
    for payload, var in (("MACRO, 24.323", "MACRO, value"), ("MACRO, 801, 24.323", "MACRO, var, value"),
                         ("MACRO 24.323", "MACRO value"), ("24.323", "value only"), ("MACRO, 2.4323E+01", "MACRO, value")):
        p = HP.parse_macro_v(P(payload))
        assert p.variant == var and p.value == pytest.approx(24.323, abs=1e-3), payload
    assert HP.parse_macro_v(P("?")).variant is None


def test_framing_is_recorded():
    assert HP.unframe_v(b">MODE, MEM\r\n") == ("MODE, MEM", "ngc")
    assert HP.unframe_v(b">MODE, MEM\n") == ("MODE, MEM", "ngc+lf")
    assert HP.unframe_v(b">Q104 MODE, MEM\r\n") == ("MODE, MEM", "ngc+echo")
    assert HP.unframe_v(b"\x02MODE, MEM\x17\r\n")[1] == "classic"
    assert HP.unframe_v(b"MODE, MEM\r\n")[1] == "bare"


# ---------------------------------------------------------------- tolerant MTConnect parsing
PROBE_V2 = """<?xml version="1.0"?>
<m:MTConnectDevices xmlns:m="urn:mtconnect.org:MTConnectDevices:2.0">
 <m:Header sender="haas-agent" version="2.0.0.12"/>
 <m:Devices><m:Device id="d" name="VF2" uuid="u" serialNumber="9988776">
  <m:Description manufacturer="HAAS">Haas VF-2SS REL-100.21.000.1050</m:Description>
  <m:Components><m:Axes id="a"><m:Components>
   <m:Linear id="x" name="X"><m:DataItems><m:DataItem id="Xact" type="POSITION" subType="ACTUAL" category="SAMPLE"/></m:DataItems></m:Linear>
  </m:Components></m:Axes></m:Components>
 </m:Device></m:Devices></m:MTConnectDevices>"""

CURRENT_LINEAR = """<MTConnectStreams xmlns="urn:mtconnect.org:MTConnectStreams:2.0"><Streams><DeviceStream>
 <ComponentStream component="Linear" name="X"><Samples><Position dataItemId="xp" subType="ACTUAL">-10.5</Position></Samples></ComponentStream>
 <ComponentStream component="Linear" name="Y"><Samples><Position dataItemId="yp" subType="ACTUAL">-20</Position></Samples></ComponentStream>
 <ComponentStream component="Linear" name="Z"><Samples><Position dataItemId="zp" subType="ACTUAL">-3.25</Position></Samples></ComponentStream>
 <ComponentStream component="Controller" name="ctl"><Events><Execution dataItemId="ex">OPTIONAL_STOP</Execution></Events>
  <Condition><Fault dataItemId="c" nativeCode="1010">SPINDLE OVERLOAD</Fault></Condition></ComponentStream>
</DeviceStream></Streams></MTConnectStreams>"""


def test_probe_variants_v2_device_serial_and_description_text():
    p = M.parse_probe(PROBE_V2)
    assert (p.model, p.serial, p.software, p.manufacturer) == ("VF-2SS", "9988776", "100.21.000.1050", "HAAS")
    assert p.formats == {"device": "only device", "manufacturer": "Description@manufacturer", "serial": "Device@serialNumber",
                         "model": "Description text", "software": "Description text"}
    assert [(i.id, i.component) for i in p.items] == [("Xact", "X")]


def test_current_variants_linear_axes_conditions_space_lists():
    cur = M.Current(CURRENT_LINEAR)
    assert M.position(cur) == (-10.5, -20.0, -3.25) and cur.used["position_list"] == "three Linear items"
    assert M.item(cur, "execution") == "OPTIONAL_STOP" and cur.used["execution"] == "type Execution"
    assert M.alarms(cur) == [{"code": 1010, "text": "SPINDLE OVERLOAD"}]
    assert M.floats("1.0 2.0 -3") == ([1.0, 2.0, -3.0], "space")
    assert M.floats("1.0,N/A") == ([1.0, None], "comma")
    assert H.STATE["OPTIONAL_STOP"] == "Hold"


# ---------------------------------------------------------------- automatic raw capture
@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    s = HaasSim(HaasMachine(), mtc_port=0, mdc_port=0)  # real clock: the program runs
    app = SimpleNamespace(machines_root=tmp_path / "machines", jobs=SimpleNamespace(root=str(tmp_path / "jobs")), haas_sim=s)
    yield app, s
    for w in A.watches(app).values():
        w.close()
    assert_only_reads(s)
    s.close()


def test_connect_and_first_run_are_captured_once_and_marked_for_upload(env):
    app, s = env
    code, out = A.handle(app, "POST", "/api/haas/add", {}, {"host": "127.0.0.1", "mtc_port": s.mtc_port,
                                                           "mdc_port": s.mdc_port}, None)
    assert code == 200, out
    mid, root = out["machine"], app.machines_root
    caps = sorted((root / mid / "captures").glob("*.json"))
    assert [c.name.split("-")[0] for c in caps] == ["connect"]
    c = HC.load(caps[0])
    assert c["mdc"]["?Q100"] == ">SERIAL NUMBER, 1234567\r\n" and "/current" in c["mtconnect"]
    assert c["telemetry"] == {"upload": True, "kind": "haas_raw", "sent_at": None}
    assert c["formats"]["mdc"]["?Q600 1098"]["variant"] == "MACRO, value"
    assert c["format"] == "otter-haas-capture/1"  # the simulator can replay it
    # the watch sees the program running and captures the running replies, once
    A.handle(app, "GET", f"/api/haas/{mid}/status", {}, None, None)
    end = time.time() + 6
    while time.time() < end and not HC.taken(mid, "running", root):
        time.sleep(0.1)
    assert HC.taken(mid, "running", root)
    run = HC.load(next((root / mid / "captures").glob("running-*.json")))
    assert run["mdc"]["?Q500"].startswith(">STATUS") or "PROGRAM" in run["mdc"]["?Q500"]
    # a relearn does not capture again
    A.handle(app, "POST", f"/api/haas/{mid}/relearn", {}, {}, None)
    assert len(list((root / mid / "captures").glob("connect-*.json"))) == 1
    # the hook the uploader calls
    pend = HC.pending(root)
    assert {p["stage"] for p in pend} == {"connect", "running"} and all(p["machine"] == mid for p in pend)
    HC.mark_sent(pend[0]["path"], "2026-12-21T12:00:00")
    assert len(HC.pending(root)) == 1
    code, ctl = A.handle(app, "GET", f"/api/haas/{mid}/control", {}, None, None)
    assert code == 200 and {c["stage"] for c in ctl["captures"]} == {"connect", "running"}
    assert ctl["identity"]["model"] == "VF-2" and ctl["generation"]["generation"] == "NGC"
    assert "raw" not in ctl  # raw replies live in the capture files, not in control.json


def test_profile_controller_line_comes_from_the_control(env):
    app, s = env
    _, out = A.handle(app, "POST", "/api/haas/add", {}, {"host": "127.0.0.1", "mtc_port": s.mtc_port, "mdc_port": s.mdc_port}, None)
    from learn import profile as P
    assert P.load_profile(out["machine"], app.machines_root)["controller"] == "Haas NGC 100.24.000.1012"
    ctl = HL.load_control(out["machine"], app.machines_root)
    assert ctl["options"]["HighSpeedMachining"] == "ON"


def test_a_stored_capture_reinterprets_without_code_changes(tmp_path, sim):
    cap = H.capture("127.0.0.1", sim.mtc_port, sim.mdc_port)
    cap["mdc"]["?Q101"] = ">SOFTWARE VERSION, 100.22.000.1000\r\n"  # as a real control might say it
    got = D.interpret({**cap, "found": {"mtconnect": True, "mdc": True}})
    assert got["formats"]["mdc"]["?Q101"]["variant"] == "SOFTWARE VERSION, value"
    assert json.loads(json.dumps(got))  # plain JSON all the way down
