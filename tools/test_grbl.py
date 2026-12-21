"""GrblLink against FakeGrbl: protocol handling, logging, refusals, alarm."""
import json

import pytest

from grbl import FakeGrbl, GrblError, GrblLink
from policy import Limits, Policy, Refused

LIM = Limits(max_step_mm=1.0, max_excursion_mm=2.0, max_feed=300.0, axes=frozenset("Y"))


def link(tmp_path, **kw):
    fake = FakeGrbl(**kw)
    return fake, GrblLink(fake, tmp_path / "raw.jsonl", Policy(LIM, allow_unlock=True))


def test_move_waits_for_ok_and_idle(tmp_path):
    fake, g = link(tmp_path)
    g.send("G91 G21 G94 G1 Y-0.100 F30")
    s = g.wait_idle()
    assert s.state == "Idle" and s.mpos[1] == pytest.approx(-0.1)
    g.close()


def test_refused_line_never_reaches_controller(tmp_path):
    fake, g = link(tmp_path)
    with pytest.raises(Refused):
        g.send("M3 S10000")
    with pytest.raises(Refused):
        g.send("$100=41")
    assert not any(r.startswith(("M3", "$100")) for r in fake.received)
    g.close()


def test_every_byte_logged(tmp_path):
    fake, g = link(tmp_path)
    g.send("$I")
    g.poll()
    g.close()
    rows = [json.loads(x) for x in (tmp_path / "raw.jsonl").read_text().splitlines()]
    dirs = {r["dir"] for r in rows}
    assert {"tx", "rx", "tx_rt"} <= dirs
    assert any(r["data"].startswith("Grbl 1.1f") for r in rows)


def test_alarm_blocks_moves_until_unlock(tmp_path):
    fake, g = link(tmp_path, alarm=True)
    g.poll()
    with pytest.raises(GrblError):
        g.send("G91 G21 G94 G1 Y0.1 F30")
    g.send("$X")
    g.send("G91 G21 G94 G1 Y0.1 F30")
    assert g.wait_idle().mpos[1] == pytest.approx(0.1)
    g.close()


def test_error_reply_raises(tmp_path):
    fake, g = link(tmp_path)
    fake.state = "Alarm"  # controller rejects with error:9 even though link thinks it is fine
    with pytest.raises(GrblError):
        g.send("G91 G21 G94 G1 Y0.1 F30")
    g.close()


def test_stop_now_sends_hold_then_reset(tmp_path):
    fake, g = link(tmp_path)
    g.stop_now()
    g.close()
    rx = fake.received
    i = len(rx) - 1 - rx[::-1].index("!")
    assert rx[-1] == "\x18" and set(rx[i + 1:-1]) <= {"?"}  # hold first, reset last, only queries between
