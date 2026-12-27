"""Every machine a person can pick in setup has its own short name: setup takes a machine already
in the list by that name, so two models sharing one would open the wrong machine's numbers."""
import json
from collections import Counter

from studioapi import profiles as PR


def test_no_two_configurations_share_a_short_name():
    names = [(o.get("short") or o.get("name"), f.name) for f in sorted(PR.LIBRARY.glob("*.json"))
             for a in (json.loads(f.read_text()).get("configure") or {}).get("axes", []) if a["key"] == "size"
             for o in a["options"]]
    assert len(names) > 20
    twice = {n for n, k in Counter(n for n, _ in names).items() if k > 1}
    assert not twice, [x for x in names if x[0] in twice]
