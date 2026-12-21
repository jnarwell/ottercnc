"""Feed scheduling: faster only where the tool cuts less than the program's heaviest cut."""
from cam import feedsched as fs

D = 3.0


def _prog():
    # full slot along X, then a light 0.5 mm side pass back along it, then a Z ramp, then air
    return [fs.Move(0, 0, 5, 600), fs.Move(0, 0, -0.5, 120), fs.Move(20, 0, -0.5, 600),
            fs.Move(20, 0.5, -0.5, 600), fs.Move(0, 0.5, -0.5, 600),
            fs.Move(0, 0.5, -1.0, 120), fs.Move(0, 0.5, 5, 600), fs.Move(10, 10, 5, 600)]


def test_full_slot_keeps_its_feed_and_light_pass_speeds_up_within_limits():
    out, s = fs.schedule(_prog(), D)
    slot = [m for m in out if m.z == -0.5 and 0 < m.x <= 20 and m.y == 0]
    assert slot and all(m.f == 600 for m in slot)
    light = [m for m in out if m.z == -0.5 and m.y == 0.5 and m.x < 20]
    assert light and all(600 < m.f <= min(fs.MAX_FEED, 600 * fs.MAX_SCALE) for m in light)
    assert s["saving_pct"] > 0


def test_z_moves_keep_the_written_feed_and_air_only_takes_the_caps():
    out, _ = fs.schedule(_prog(), D)
    assert [m.f for m in out if m.z == -1.0] == [120]
    assert out[-1].f == min(fs.MAX_FEED, 600 * fs.MAX_SCALE)


def test_load_never_exceeds_the_programs_own_maximum():
    out, s = fs.schedule(_prog(), D)
    g = fs.Grid((-5, -5), (25, 15), D)
    prev = out[0]
    for m in out[1:]:
        if m.z < 0 and m.z == prev.z:
            x = g.sweep(m.z, (prev.x, prev.y), (m.x, m.y))
            assert m.f * x <= s["max_mrr_rel"] + 1
            assert m.f * fs.chip_factor(x) <= s["max_chip_rel"] + 1
        elif m.z < 0:
            g.sweep(m.z, (prev.x, prev.y), (m.x, m.y))
        prev = m
