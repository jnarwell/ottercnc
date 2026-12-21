"""Sound suite analysis: segments marked by wall-clock time, cut out of the time-stamped
recording, measured. Synthetic signals with known answers."""
import csv
import wave

import numpy as np
import pytest

import soundsuite as ss

FS = 48_000


def spindle_tone(rpm, secs, flutes=2, fs=FS, noise=0.01, seed=0):
    t = np.arange(int(secs * fs)) / fs
    f = rpm / 60.0
    # spindle line (runout) plus six decaying tooth-pass harmonics, as a real router shows
    x = 0.05 * np.sin(2 * np.pi * f * t) + sum(0.2 / k * np.sin(2 * np.pi * k * flutes * f * t) for k in range(1, 7))
    return x + noise * np.random.default_rng(seed).standard_normal(len(t))


def taps(freqs, n=4, gap=1.0, fs=FS, decay=0.05, seed=1):
    rng = np.random.default_rng(seed)
    x = 0.002 * rng.standard_normal(int((n * gap + 0.5) * fs))
    for i in range(n):
        s = int((0.3 + i * gap) * fs)
        t = np.arange(int(0.4 * fs)) / fs
        x[s:s + len(t)] += sum(0.5 * np.exp(-t / decay) * np.sin(2 * np.pi * f * t) for f in freqs)
    return x


def write_rec(tmp_path, x, t0, fs=FS):
    """One recorded segment as audio.py writes it: a .wav plus its anchors."""
    d = tmp_path / "audio"
    d.mkdir(exist_ok=True)
    stem = d / f"audio-{int(t0)}"
    with wave.open(str(stem) + ".wav", "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(fs)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    with open(str(stem) + ".anchors.csv", "w", newline="") as f:
        cw = csv.writer(f)
        cw.writerow(["sample", "t"])
        for n in range(0, len(x), 4800):
            cw.writerow([n, t0 + n / fs])
    return d


def test_spindle_speed_found_from_the_dial_setting_across_the_range():
    """The dial's nominal speed picks the octave; the measured speed may be well off it."""
    for dial, rpm in ((1, 10_900), (3, 16_000), (4, 22_000), (5, 27_000), (6, 31_500)):
        out = ss.analyse(f"spindle dial {dial}", spindle_tone(rpm, 4.0), FS)
        assert out["dial"] == dial
        assert out["rpm"] == pytest.approx(rpm, rel=0.01), out
        assert out["heard_frac"] > 0.9


def test_tap_finds_each_tap_and_the_ringing_modes():
    out = ss.tap_segment(taps([1830.0, 3420.0]), FS)
    assert out["taps"] == 4
    modes = [m["hz"] for m in out["modes"][:2]]
    assert sorted(modes) == pytest.approx([1830.0, 3420.0], abs=6.0)
    assert out["modes"][0]["seen_in"] == 4


def test_cut_out_by_wall_clock_across_segment_files(tmp_path):
    t0 = 1_800_000_000.0
    d = write_rec(tmp_path, spindle_tone(10_900, 6.0), t0)
    write_rec(tmp_path, spindle_tone(22_000, 6.0, seed=3), t0 + 6.0)
    x = ss.audio_between(d, t0 + 1.0, t0 + 5.0)
    assert len(x) == pytest.approx(4.0 * FS, abs=FS * 0.02)
    assert ss.analyse("spindle dial 1", x, FS)["rpm"] == pytest.approx(10_900, rel=0.01)
    y = ss.audio_between(d, t0 + 7.0, t0 + 11.0)
    assert ss.analyse("spindle dial 4", y, FS)["rpm"] == pytest.approx(22_000, rel=0.01)
    with pytest.raises(LookupError, match="no recording"):
        ss.audio_between(d, t0 + 100, t0 + 101)


def test_marks_round_trip_and_report(tmp_path):
    t0 = 1_800_000_000.0
    d = write_rec(tmp_path, np.concatenate([spindle_tone(10_900, 5.0), taps([2000.0], n=3, gap=1.0)]), t0)
    marks = tmp_path / "marks.csv"
    ss.mark(marks, "spindle dial 1", "start", t0 + 0.5)
    ss.mark(marks, "spindle dial 1", "end", t0 + 4.5)
    ss.mark(marks, "tap router off", "start", t0 + 5.0)
    ss.mark(marks, "tap router off", "end", t0 + 8.4)
    rows = ss.report(marks, d)
    by = {r["label"]: r for r in rows}
    assert by["spindle dial 1"]["rpm"] == pytest.approx(10_900, rel=0.01)
    assert by["tap router off"]["taps"] == 3 and by["tap router off"]["modes"][0]["hz"] == pytest.approx(2000, abs=6)
    with pytest.raises(ValueError, match="no start"):
        ss.mark(marks, "motion F1000", "end", t0 + 9)


# ------------------------------------------------------------ the guided suite (2026-12-19)
def test_sound_suite_is_prompts_and_listens_only_and_passes_preflight():
    import program
    import suites
    tests = suites.suites()["sound"]
    keys = [t.key for t in tests]
    assert keys == ["S1-spindle-dials", "S2-tap", "S3-motion"]
    for t in tests[:2]:  # S1, S2: nothing moves (S3 is checked on its own below)
        assert not t.contact and t.analysis == "sound"
        assert all(isinstance(s, (program.Prompt, program.Listen)) for s in t.steps)
        assert not any(isinstance(s, program.MOVING) for s in t.steps)
        program.preflight(t)  # no refusal
    labels = [s.label for s in tests[0].steps if isinstance(s, program.Listen)]
    assert labels == [f"spindle dial {d}" for d in range(1, 7)]
    for x in suites.SETUPS:  # offered on every setup, unchanged
        assert [t.key for t in suites.suites(x)["sound"]] == keys


def test_sound_analysis_reads_the_listen_spans_from_the_day_recording(tmp_path):
    import analyze
    from executor import TestData
    import suites
    t0 = 1_797_700_000.0
    x = np.concatenate([spindle_tone(10_900, 6.0), taps([1830.0, 3420.0], n=4)])
    day = tmp_path / "2026-12-19"
    (day / "rec").mkdir(parents=True)
    write_rec(day / "rec", x, t0)
    test = suites.suites()["sound"][0]
    td = TestData(test, tmp_path / "run")
    td.extra["root"] = str(day / "runs")
    td.marks += [(t0 + 0.5, "listen_start", "spindle dial 1"), (t0 + 5.5, "listen_end", "spindle dial 1"),
                 (t0 + 6.0, "listen_start", "tap bit"), (t0 + 10.4, "listen_end", "tap bit")]
    out = analyze.run("sound", td, None)
    rows = {r["label"]: r for r in out["segments"]}
    assert rows["spindle dial 1"]["rpm"] == pytest.approx(10_900, rel=0.01)
    assert rows["tap bit"]["taps"] == 4
    assert out["headline"].startswith("dial 1: 10,") and "tap bit: 4 taps" in out["headline"]


# ------------------------------------------------------------ S3: the machine's own motion
def test_motion_segment_finds_the_stepper_line_for_the_feed():
    fs = FS
    t = np.arange(int(4 * fs)) / fs
    x = 0.05 * np.sin(2 * np.pi * 666.7 * t) + 0.005 * np.random.default_rng(3).standard_normal(len(t))
    out = ss.motion_segment(x, fs, feed=1000.0)
    assert out["step_hz"] == pytest.approx(666.7, rel=1e-3)
    assert out["step_line_db"] > 20.0
    assert abs(out["peaks"][0]["hz"] - 666.7) < 5


def test_motion_suite_stays_in_the_air_and_passes_preflight():
    import program
    import suites
    (s3,) = [t for t in suites.suites()["sound"] if t.key == "S3-motion"]
    assert not s3.contact and s3.fence.allow_z
    program.preflight(s3)
    z = 0.0
    zmin = 0.0
    feeds = set()
    for s in s3.steps:
        ms = s.moves if isinstance(s, program.Path) else (s,) if isinstance(s, program.Move) else ()
        for m in ms:
            feeds.add(m.feed)
            if m.axis == "Z":
                z += m.dist
                zmin = min(zmin, z)
    assert zmin >= 0.0 and abs(z) < 1e-9  # Z never goes below where it started, and comes back
    assert {300.0, 1000.0, 2500.0} <= feeds
    assert isinstance(s3.steps[0], program.Prompt) and "OFF" in s3.steps[0].text


def test_sound_analysis_cuts_each_move_out_and_reads_its_stepper_line(tmp_path):
    import analyze
    from executor import TestData
    import suites
    t0 = 1_797_700_000.0
    t = np.arange(int(6 * FS)) / FS
    x = 0.05 * np.sin(2 * np.pi * 200.0 * t) + 0.003 * np.random.default_rng(4).standard_normal(len(t))
    day = tmp_path / "2026-12-19"
    (day / "rec").mkdir(parents=True)
    write_rec(day / "rec", x, t0)
    td = TestData([t for t in suites.suites()["sound"] if t.key == "S3-motion"][0], tmp_path / "run")
    td.extra["root"] = str(day / "runs")
    td.marks += [(t0 + 0.5, "move_start", "X+20.0000F300;X-20.0000F300"), (t0 + 5.5, "move_end", "")]
    out = analyze.run("sound", td, None)
    (row,) = out["segments"]
    assert row["label"].startswith("move X F300") and row["step_hz"] == pytest.approx(200.0)
    assert row["step_line_db"] > 20
