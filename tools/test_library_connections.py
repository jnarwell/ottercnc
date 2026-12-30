"""Every preset in studioapi/library/ says how the machine connects and which tool setters and touch
probes its maker offers, each entry with its source (docs/machines/CONNECTIONS.md is the table)."""
import json
from pathlib import Path

import pytest

from studioapi import profiles as PR

FILES = sorted(PR.LIBRARY.glob("*.json"))
REPO = Path(__file__).resolve().parent.parent

TRANSPORTS = {"usb-serial", "network", "linuxcnc", "other"}
OTTERCNC = {"supported", "read only", "not supported by OtterCNC"}
KINDS = {"tool length setter", "XYZ touch plate", "Z touch plate", "3D probe"}
AVAILABILITY = {"built in", "in the box", "optional extra", "not offered", "not known"}


def _sourced(e, key="source", says="says"):
    """A URL or a file in this repo, and the words it says."""
    src = e.get(key)
    assert isinstance(src, str) and src.strip(), f"{key} missing"
    if not src.startswith("https://"):
        assert (REPO / src).is_file(), f"{key} {src!r} is neither an https URL nor a repo file"
    assert isinstance(e.get(says), str) and e[says].strip(), f"{says} missing for {src}"


def test_every_preset_is_covered():
    assert len(FILES) >= 16


@pytest.mark.parametrize("f", FILES, ids=lambda f: f.stem)
def test_connections_are_sourced(f):
    d = json.loads(f.read_text())
    conns = d.get("connections")
    assert isinstance(conns, list) and conns, "no connections"
    for c in conns:
        assert c["transport"] in TRANSPORTS, c["transport"]
        assert c["detail"].strip()
        assert c["ottercnc"] in OTTERCNC, c["ottercnc"]
        _sourced(c, "ottercnc_source", "ottercnc_says")
        _sourced(c)
        if "also" in c:
            _sourced(c["also"])


@pytest.mark.parametrize("f", FILES, ids=lambda f: f.stem)
def test_probing_is_sourced(f):
    d = json.loads(f.read_text())
    probes = d.get("probing")
    assert isinstance(probes, list) and probes, "no probing"
    for p in probes:
        assert p["product"].strip()
        assert p["kind"] in KINDS, p["kind"]
        assert p["availability"] in AVAILABILITY, p["availability"]
        if p["availability"] == "not known":
            assert p.get("reason", "").strip(), f"{p['product']}: a 'not known' says why"
            if "source" in p:
                _sourced(p)
        else:
            _sourced(p)
        for k in ("also", "availability_source"):
            if k in p:
                _sourced(p[k])


def test_no_dashes_in_the_new_fields():
    for f in FILES:
        d = json.loads(f.read_text())
        text = json.dumps([d["connections"], d["probing"]], ensure_ascii=False)
        assert "\u2014" not in text and "\u2013" not in text, f.stem


@pytest.mark.parametrize("f", FILES, ids=lambda p: p.stem)
def test_usable_links_say_whether_a_real_machine_was_tried(f):
    """A link OtterCNC can use says if it was tried on a real machine; "yes" names the capture that shows it."""
    for c in json.loads(f.read_text()).get("connections", []):
        if c["ottercnc"] in ("supported", "read only"):
            assert c.get("tried_on_real_machine") in ("yes", "no"), (f.stem, c["detail"])
            if c["tried_on_real_machine"] == "yes":
                assert c.get("tried_evidence"), (f.stem, c["detail"])
