"""MTConnect from real agents (fixtures/haas_mtc/, each file names its source): Haas NGC on
100.21 and 100.22 (xyzact or per-axis items, alarm 107, Setting 9 inch), the MTConnect 2.8 demo agent
(several devices, an Agent device, UNAVAILABLE), the cppagent 1.1 Haas and 1.3 device files. Then the
simulator serving those replies, MDC-only and MTConnect-only controls, and the Get more guide."""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from controllers import haas as H
from controllers import haas_api as A
from controllers import haas_mtc as M
from controllers import machine_guide as G
from controllers.haas_sim import HaasSim, variant_pages, variants
from test_haas_adapter import assert_only_reads

FIX = Path(__file__).parent / "controllers" / "fixtures" / "haas_mtc"
# real agent replies from repos without a licence stay private: the public build skips these
pytestmark = pytest.mark.skipif(not FIX.is_dir(), reason="private MTConnect fixtures not in this build")


def page(name: str, which: str = "current") -> str:
    return (FIX / name / f"{which}.xml").read_text()


def both(name: str, which: str = "current", device: str | None = None):
    p = M.parse_probe(page(name, "probe"), device)
    return p, M.Current(page(name, which), p)


# ---------------------------------------------------------------- the fixtures themselves
def test_every_fixture_names_its_source():
    files = sorted(FIX.glob("*/*.xml"))
    assert len(files) >= 11
    for f in files:
        head = f.read_text()[:900]
        assert "Source: http" in head and "Published by:" in head, f
        assert not re.search("[\u2013\u2014]", f.read_text()), f


# ---------------------------------------------------------------- Haas NGC, real replies
def test_vf6_100_21_1101_xyzact_and_limit_lists():
    p, cur = both("ngc-vf6-100.21.000.1101")
    assert (p.model, p.software, p.sender, p.device_name, p.netshare) == ("VF-6/40", "100.21.000.1101", "NGC", "VF-6/40", "HaasCNC999999")
    assert p.version.startswith("1.2") and p.formats["position_units"] == "MILLIMETER"
    assert M.position(cur) == pytest.approx((-709.3683, 0.0, 0.0), abs=1e-3) and cur.used["position"] == "id xyzact"
    hi, lo, how = M.limits(cur)
    assert how == "lists" and lo == [-1626.0, -813.0, -738.256]
    # Setting 9 is 0 (inch) while every value stays in mm: the X span 1626 mm is the VF-6's 64 in
    assert M.control_units(cur)[0] == "inch" and 1626.0 / 25.4 == pytest.approx(64.0, abs=0.05)
    assert M.item(cur, "execution") == "STOPPED" and M.item(cur, "program") == "CBH16441.NC" and M.alarms(cur) == []
    assert M.item(cur, "max_rpm") == "8100"
    pr = M.probing(cur)
    assert pr["probe_tools"] == [30] and 2 in pr["tools_probe_type"] and pr["probe_type_values"] == [2]


def test_vf6_100_21_1133_per_axis_items_no_xyzact():
    p, cur = both("ngc-vf6-100.21.000.1133")
    assert "xyzact" not in p.item_ids() and "x_axis_actual_position" in p.item_ids()
    assert M.position(cur) == pytest.approx((-1121.918, -574.421, -128.884), abs=1e-3)
    assert cur.used["position_list"] == "per-axis Haas items"
    hi, lo, how = M.limits(cur)
    assert how == "per-axis items" and lo == [-1626.0, -813.0, -741.768] and hi[:2] == [0.0, 0.0]


def test_umc500ss_100_22_idle_and_alarm():
    p, cur = both("ngc-umc500ss-100.22.000.1014")
    assert (p.model, p.serial, p.software) == ("UMC-500SS", "1194264", "100.22.000.1014")
    assert M.alarms(cur) == [] and M.item(cur, "max_rpm") == "12000"
    opts = M.options(cur, p)
    assert opts["RigidTappingEnabled"] == "true" and opts["HiSpeedMachiningEnabled"] == "true" and "TscEnabled" in opts
    _, cur = both("ngc-umc500ss-100.22.000.1014", "current-alarm")
    assert M.alarms(cur) == [{"code": 107, "text": "107 EMERGENCY STOP"}]
    assert H.STATE.get((M.item(cur, "execution") or "").upper()) == "Idle"


# ---------------------------------------------------------------- other agents and versions
def test_mtconnect_2_8_demo_several_devices_agent_unavailable():
    p = M.parse_probe(page("mtconnect-demo-2.8", "probe"))
    assert p.version.startswith("2.8") and "Agent" not in p.devices and set(p.devices) == {"OKUMA", "Mazak"}
    assert p.formats["device"] == "first of 2 devices"
    p, cur = both("mtconnect-demo-2.8", device="Mazak")
    assert p.device_name == "Mazak" and cur.device == "Mazak" and p.formats["device"] == "named"
    # machine coordinates (Xabs, coordinateSystemIdRef machcoord), not the work position (Xpos)
    assert M.position(cur) == pytest.approx((-457.769087, -210.305396, -378.317252))
    assert "machine coordinates" in cur.used["position_X"]
    assert M.item(cur, "execution") == "ACTIVE"
    assert cur.text("auto_time", ids=("auto_time",)) is None  # UNAVAILABLE reads as nothing
    assert M.control_units(cur) == (None, "not published") and M.limits(cur) is None


@pytest.mark.parametrize("name,device,ns", [("cppagent-haas-1.1", "Haas_1", "1.1"), ("cppagent-1.3", "LinuxCNC", "1.3")])
def test_older_namespaces_parse(name, device, ns):
    xml = page(name, "probe")
    assert f"MTConnectDevices:{ns}" in xml
    p = M.parse_probe(xml)
    assert p.device_name == device and p.items
    if name == "cppagent-haas-1.1":
        assert p.manufacturer == "Haas" and {("x1", "X"), ("y1", "Y"), ("z1", "Z")} <= {(i.id, i.component) for i in p.items}


# ---------------------------------------------------------------- the simulator serves real replies
def _reader(s: HaasSim, **kw) -> H.HaasReader:
    return H.HaasReader("127.0.0.1", s.mtc_port or 1, s.mdc_port or 1, timeout=1.0, gap_s=0, **kw)


@pytest.mark.parametrize("v", ["ngc-vf6-100.21.000.1101", "ngc-vf6-100.21.000.1133", "ngc-umc500ss-100.22.000.1014"])
def test_reader_on_each_real_variant(v):
    from learn import haas_learn as HL
    s = HaasSim(mtc_port=0, mdc_port=0, variant=v)
    try:
        r = _reader(s)
        read = HL.read_control(r)
        assert read["identity"]["model"] == M.parse_probe(variant_pages(v)["/probe"]).model
        assert read["travel_mm"]["x"] > 600 and read["max_rpm"] in (8100.0, 12000.0)
        assert read["control"]["probing"]["published"] and read["control"]["netshare"].startswith("HaasCNC")
        assert read["tool_table"] and read["work_offsets"]["G54"]
        snap = r.snapshot()
        assert snap["machine_mm"] is not None and snap["execution"] == "STOPPED" and snap["load_pct"] is not None
    finally:
        assert_only_reads(s)
        s.close()


def test_mtconnect_only_units_come_from_setting_9():
    s = HaasSim(mtc_port=0, mdc_port=0, variant="ngc-vf6-100.21.000.1133", mdc=False)
    try:
        r = _reader(s)
        assert r.units() == "inch" and "Dimensioning" in r.units_source
    finally:
        s.close()


def test_variants_listed():
    assert {"ngc-vf6-100.21.000.1133", "mtconnect-demo-2.8"} <= set(variants())


# ---------------------------------------------------------------- one link only
def test_mdc_only_says_what_is_missing_and_how():
    s = HaasSim(mtc_port=0, mdc_port=0, mtc=False)
    try:
        f = _reader(s).probe()
        pub = f.public("ip")
        assert pub["ok"] and set(pub["missing"]) == {"mtconnect"}
        assert "travel limits" in pub["missing"]["mtconnect"] and "8082" in pub["enable"]["mtconnect"]["step"]
        assert "MachineMetrics" in pub["enable"]["mtconnect"]["source"]
        assert f.message("ip").startswith("Only MDC answers")
    finally:
        s.close()


def test_mtconnect_only_says_spindle_load_is_missing():
    s = HaasSim(mtc_port=0, mdc_port=0, mdc=False, variant="ngc-umc500ss-100.22.000.1014")
    try:
        pub = _reader(s).probe().public("ip")
        assert set(pub["missing"]) == {"mdc"} and "spindle load" in pub["missing"]["mdc"][0]
        assert "Setting 143" in pub["enable"]["mdc"]["step"]
    finally:
        s.close()


def test_snapshot_keeps_mtconnect_when_mdc_drops():
    s = HaasSim(mtc_port=0, mdc_port=0, variant="ngc-vf6-100.21.000.1133")
    try:
        r = _reader(s)
        r.probe()
        s.set_services(mdc=False)
        r.mdc.close()
        snap = r.snapshot()
        assert snap["machine_mm"] is not None and snap["program"] == "O16027.nc" and "mdc" in snap["errors"]
    finally:
        s.close()


def test_agent_on_another_port_is_found(monkeypatch):
    s = HaasSim(mtc_port=0, mdc_port=0, variant="ngc-vf6-100.21.000.1101")
    try:
        monkeypatch.setattr(H.HP, "MTC_DEFAULT_PORT", 9)  # the port asked for is "the default", and closed
        monkeypatch.setattr(H, "MTC_OTHER_PORTS", (s.mtc_port,))
        r = H.HaasReader("127.0.0.1", 9, s.mdc_port, timeout=1.0, gap_s=0)
        f = r.probe()
        assert f.mtconnect and f.mtc_port == s.mtc_port and r.mtc_port == s.mtc_port
    finally:
        s.close()


# ---------------------------------------------------------------- the guide
@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    sim = HaasSim(mtc_port=0, mdc_port=0, variant="ngc-vf6-100.21.000.1101")
    sim.set_services(mtc=False)  # MTConnect off at the control; its port is kept for when it is turned on
    app = SimpleNamespace(machines_root=tmp_path / "machines", jobs=SimpleNamespace(root=str(tmp_path / "jobs")))
    yield app, sim, tmp_path
    for w in A.watches(app).values():
        w.close()
    assert_only_reads(sim)
    sim.close()


def _status(g: dict) -> dict:
    return {c["id"]: c["status"] for c in g["checks"]}


def test_guide_haas_steps_and_check_again(env):
    app, sim, tmp = env
    code, out = A.handle(app, "POST", "/api/haas/add", {}, {"host": "127.0.0.1", "mtc_port": sim._ports["mtc"],
                                                          "mdc_port": sim.mdc_port}, None)
    assert code == 200, out  # MDC only: the machine is kept
    A.remember(app, out["machine"], out["name"], "127.0.0.1")
    mid = out["machine"]
    g = G.guide(app, mid)
    st = _status(g)
    assert st["network"] == "on" and st["mdc"] == "on" and st["mtconnect"] == "off" and st["programs"] == "off"
    assert st["spindle_probe"] == "unknown"  # nothing to see without MTConnect
    mtc = next(c for c in g["checks"] if c["id"] == "mtconnect")
    assert mtc["steps"] and mtc["unverified"] and set(mtc["sources"]) <= set(G.SOURCES)
    assert any("Read the machine" in x for x in g["summary"]["can"])
    assert any("MTConnect" in x for x in g["summary"]["cannot"])
    # the machinist turns MTConnect on; Check again reads the control again
    sim.set_services(mtc=True)
    st = _status(G.guide(app, mid))
    assert st["mtconnect"] == "on" and st["spindle_probe"] == "on" and st["tool_setter"] == "on" and st["units"] == "info"
    # the program folder: refused when unreachable, kept when writable
    code, err = A.handle(app, "POST", f"/api/haas/{mid}/folder", {}, {"folder": str(tmp / "nope")}, None)
    assert code == 409 and "not reachable" in err["error"]
    assert A.handle(app, "POST", f"/api/haas/{mid}/folder", {}, {"folder": str(tmp)}, "agent")[0] == 403
    (tmp / "share").mkdir()
    assert A.handle(app, "POST", f"/api/haas/{mid}/folder", {}, {"folder": str(tmp / "share")}, None)[0] == 200
    g = G.guide(app, mid)
    assert _status(g)["programs"] == "on"
    for c in g["checks"]:
        for k in c["sources"]:
            assert G.SOURCES[k]["url"]


def test_guide_grbl_and_linuxcnc_structure():
    text = "$20=0\n$21=0\n$22=1\n$130=800.000\n$131=800.000\n$132=100.000\n$13=0\n$6=0"
    st = {c["id"]: c["status"] for c in G.grbl_checks(text)}
    assert st == {"homing": "on", "soft_limits": "off", "hard_limits": "off", "travel": "on", "probe": "unknown",
                  "report_units": "info"}
    assert all(c["status"] == "unknown" for c in G.grbl_checks(None, "not connected") if c["id"] != "report_units")
    m = {"name": "mill", "joints": [{"home_sequence": "0"}, {"home_sequence": None}],
         "axes": {"X": {"min_limit": 0.0, "max_limit": 300.0}}, "probe": {"wired": True},
         "tool_table": {"path": "tool.tbl", "tools": [{"tool": 1}]}}
    st = {c["id"]: c["status"] for c in G.lcnc_checks(m)}
    assert st == {"bridge": "on", "homing": "off", "soft_limits": "on", "probe": "on", "tool_table": "on"}
    assert G.lcnc_checks(None)[0]["status"] == "off"


def test_guide_text_has_no_dashes():
    import inspect
    src = inspect.getsource(G)
    assert not re.search("[\u2013\u2014]", src)


def test_guide_grbl_missing_setting_and_summary_words():
    cs = G.grbl_checks("$130=800\n$131=800\n$132=100\n$13=0")
    hom = next(c for c in cs if c["id"] == "homing")
    assert hom["status"] == "unknown" and "not in this controller's settings report" in hom["found"]
    s = G.summary("grbl", cs)
    assert s["can"] == ["Plan inside the travel the controller reports"]
    assert any(x.startswith("Home to a known machine zero") for x in s["cannot"])


def test_guide_profile_only_machine(tmp_path, monkeypatch):
    from studioapi import settings as S
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    app = SimpleNamespace(machines_root=tmp_path / "machines")
    S.update(app, {"machines": [{"id": "m1", "name": "Router", "connection": {"kind": "profile-only"}}]})
    g = G.guide(app, "m1")
    assert g["family"] == "none" and g["checks"][0]["status"] == "off" and g["checks"][0]["check"] == "person"
    code, _ = G.handle(app, "GET", "/api/getmore/nope", {}, None, None)
    assert code == 404
