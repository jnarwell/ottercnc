"""A8: starting templates (not a "community" library), profile import from a URL, and an export
bundle in the profile format. A4: a probe entry (BitSetter / touch plate) on the machine, with
an honest message; probing moves stay disabled."""
from __future__ import annotations

import http.server
import json
import threading

from agentapi.testing import req
from test_studioapi import server  # noqa: F401


def _serve(payload: bytes, ctype: str = "application/json"):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_templates_are_named_honestly(server):  # noqa: F811
    port, _ = server
    _, lib = req(port, "GET", "/api/studio/library")
    assert lib["title"] == "Starting templates"
    for p in lib["profiles"]:
        assert p["source"] in ("template", "shared file")
        assert not _named_community(p), p["key"]


SOURCE_KEYS = {"source", "sources", "url", "urls", "ref", "refs", "says"}  # "says": the source's own words, quoted


def _named_community(d, key: str = "") -> list[str]:
    """Where a template calls itself a "community" anything: names, labels, notes. A citation is not
    a name, so values under a source key and bare URLs are left out (community.carbide3d.com is a
    vendor forum Studio cites, e.g. 'https://community.carbide3d.com/t/...')."""
    if key in SOURCE_KEYS:
        return []
    if isinstance(d, dict):
        return [hit for k, v in d.items() for hit in _named_community(v, str(k).lower())]
    if isinstance(d, list):
        return [hit for v in d for hit in _named_community(v, key)]
    if isinstance(d, str):
        bare = " ".join(w for w in d.split() if not w.lower().startswith(("http://", "https://")))
        return [f"{key}: {d}"] if "community" in bare.lower() else []
    return []


def test_the_community_rule_catches_names_not_citations():
    assert _named_community({"name": "Community library"})
    assert _named_community({"configure": {"sub": "community build"}})
    assert _named_community({"file": {"notes": "values from the community"}})
    assert not _named_community({"params": {"x": {"source": "Carbide 3D forum, community.carbide3d.com/t/123"}}})
    assert not _named_community({"sim": {"errors": {"lost_motion_x_um": {"source": "see thread",
                                                                         "url": "https://community.carbide3d.com/t/1"}}}})
    assert not _named_community({"notes": "measured: https://community.carbide3d.com/t/1 (a vendor forum)"})


def test_import_from_a_url(server):  # noqa: F811
    port, _ = server
    _, s = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    _, f = req(port, "GET", f"/api/studio/machines/{s['added']}/export")
    srv = _serve(json.dumps(f).encode())
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/m.studio-machine.json"
        code, out = req(port, "POST", "/api/studio/machines", {"from": "url", "url": url})
        assert code == 200, out
        assert out["added"].startswith(s["added"])
    finally:
        srv.shutdown()
    code, out = req(port, "POST", "/api/studio/machines", {"from": "url", "url": "file:///etc/passwd"})
    assert code == 400 and "http" in out["error"]
    bad = _serve(b"<html>not a profile</html>", "text/html")
    try:
        code, out = req(port, "POST", "/api/studio/machines",
                        {"from": "url", "url": f"http://127.0.0.1:{bad.server_address[1]}/x"})
        assert code == 400 and "JSON" in out["error"]
    finally:
        bad.shutdown()


def test_export_bundle_roundtrip(server):  # noqa: F811
    port, _ = server
    _, s = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    mid = s["added"]
    req(port, "POST", f"/api/studio/machines/{mid}/probe", {"kind": "bitsetter", "location_mpos": [-10, -20]})
    code, b = req(port, "GET", "/api/studio/bundle")
    assert code == 200 and b["format"] == "studio-machine-bundle" and b["version"] == 1
    files = b["machines"]
    assert files and all(f["format"] == "studio-machine-profile" for f in files)
    mine = next(f for f in files if f["profile"]["id"] == mid)
    assert mine["probe"]["kind"] == "bitsetter" and "history" in mine
    assert any(t["key"] == "201" for t in b["tools"])
    # the same bundle again: every machine is already here, nothing is copied
    _, before = req(port, "GET", "/api/studio/settings")
    code, out = req(port, "POST", "/api/studio/machines", {"from": "file", "file": b})
    assert code == 200, out
    assert out["added_all"] == [] and sorted(out["already_here"]) == sorted(f["profile"]["id"] for f in files)
    assert len(out["machines"]) == len(before["machines"])
    # another shop's machine (a different profile under the same id) arrives as a new machine, probe and all
    other = json.loads(json.dumps(b))
    theirs = next(f for f in other["machines"] if f["profile"]["id"] == mid)
    theirs["profile"]["name"] = "Their Shapeoko"
    code, out = req(port, "POST", "/api/studio/machines", {"from": "file", "file": {**other, "machines": [theirs]}})
    assert code == 200, out
    new = next(x for x in out["added_all"] if x.startswith(mid) and x != mid)
    _, pr = req(port, "GET", f"/api/studio/machines/{new}/probe")
    assert pr["kind"] == "bitsetter"


def test_bundle_brings_its_tools(server):  # noqa: F811
    port, _ = server
    req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    _, b = req(port, "GET", "/api/studio/bundle")
    t201 = next(t for t in b["tools"] if t["key"] == "201")
    mine = {**t201, "key": "my-8mm", "name": "8 mm 3FL", "dia_mm": 8.0, "flute_len_mm": 20.0, "stickout_mm": 25.0}
    clash = {**t201, "name": "their 201, longer", "stickout_mm": 40.0, "flute_len_mm": 32.0}
    code, out = req(port, "POST", "/api/studio/machines", {"from": "file", "file": {**b, "tools": [t201, mine, clash]}})
    assert code == 200, out
    assert "201" in out["tools_same"]
    assert "my-8mm" in out["tools_added"]
    assert len(out["tools_renumbered"]) == 1 and out["tools_renumbered"][0][0] == "201"
    _, lib = req(port, "GET", "/api/tools")
    keys = {t["key"]: t for t in lib["tools"] if t.get("in_library")}
    assert "my-8mm" in keys and keys["my-8mm"]["dia_mm"] == 8.0
    renum = out["tools_renumbered"][0][1]
    assert keys[renum]["stickout_mm"] == 40.0 and keys["201"]["stickout_mm"] == t201["stickout_mm"]
    # and again: nothing new
    code, out = req(port, "POST", "/api/studio/machines", {"from": "file", "file": {**b, "tools": [t201, mine, clash]}})
    assert code == 200 and out["tools_added"] == [], out


def test_probe_entry_is_configurable_and_probing_stays_off(server):  # noqa: F811
    port, _ = server
    _, s = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    mid = s["added"]
    code, p = req(port, "GET", f"/api/studio/machines/{mid}/probe")
    assert code == 200 and p["kind"] == "none" and p["moves_enabled"] is False
    assert p["kinds"] == ["none", "bitsetter", "touch-plate"]
    code, p = req(port, "POST", f"/api/studio/machines/{mid}/probe", {"kind": "touch-plate", "thickness_mm": 15.0})
    assert code == 200 and p["kind"] == "touch-plate" and p["thickness_mm"] == 15.0
    assert p["moves_enabled"] is False
    assert "G38" in p["if_enabled"] and "15" in p["if_enabled"]
    assert "off" in p["why_off"].lower()
    code, e = req(port, "POST", f"/api/studio/machines/{mid}/probe", {"kind": "touch-plate", "thickness_mm": -1})
    assert code == 400
    code, e = req(port, "POST", f"/api/studio/machines/{mid}/probe", {"kind": "laser"})
    assert code == 400
    # the machine service still refuses probing whatever the profile says
    import service
    assert service.probe_why()
    assert "G38.2" in service.probe_why()  # the reason names the move it never sends


def test_the_same_profile_file_twice_finds_the_machine_and_says_its_name(server):  # noqa: F811
    """Round 2, N6: a single profile file imported twice added shapeoko-4xl-2 and -3, both named
    the same, while the bundle path said "already here"."""
    port, _ = server
    _, s = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    _, f = req(port, "GET", f"/api/studio/machines/{s['added']}/export")
    _, before = req(port, "GET", "/api/studio/settings")
    for _ in range(2):
        code, out = req(port, "POST", "/api/studio/machines", {"from": "file", "file": f})
        assert code == 200, out
        assert out["added"] == s["added"] and out["already_here"] == [s["added"]]
        assert out["names"][s["added"]] == next(m["name"] for m in before["machines"] if m["id"] == s["added"])
    _, after = req(port, "GET", "/api/studio/settings")
    assert len(after["machines"]) == len(before["machines"])
