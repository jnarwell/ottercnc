"""The recorder keeps every frame + the tracker's verdict, and never blocks the camera."""
import csv
import subprocess
import sys
import time

from dialmeter import DialMeter
from recorder import QUEUE_MAX, Recorder
from sim import SimBench


def test_records_every_frame_with_verdict_and_replays(tmp_path):
    b = SimBench(fps=10)
    m = DialMeter()
    b.feed.subscribe(m.on_frame)
    rec = Recorder(tmp_path / "rec", lambda: m.last_detail, lambda: {"suite": "t", "test": "X", "msg": "hold"})
    b.feed.subscribe(rec.on_frame)
    b.feed.start()
    time.sleep(0.4)
    m.lock(b.feed.latest().gray)
    time.sleep(1.5)
    b.feed.stop()
    rec.stop()
    chunk = next((tmp_path / "rec").iterdir())
    rows = list(csv.DictReader((chunk / "frames.csv").open()))
    assert len(rows) >= 15 and rec.dropped == 0
    judged = [r for r in rows if r["status"] == "ok"]
    assert len(judged) >= 10 and all(r["div"] and r["test"] == "X" for r in judged)
    assert len(list((chunk / "dial").glob("*.jpg"))) == len(rows)
    assert list((chunk / "full").glob("*.jpg"))
    out = subprocess.run([sys.executable, "replay_rec.py", str(chunk)], capture_output=True, text=True)
    assert out.returncode == 0 and (chunk / "replay.mp4").stat().st_size > 1000, out.stderr


def test_full_queue_drops_instead_of_blocking(tmp_path):
    rec = Recorder(tmp_path / "rec", lambda: {}, lambda: {})
    rec._stop.set()  # writer parked: the queue fills
    rec._thread.join(timeout=2)

    class F:
        idx, t = 0, time.time()
        gray = __import__("numpy").zeros((8, 8), "uint8")
    t0 = time.time()
    for _ in range(200):
        rec.on_frame(F())
    assert time.time() - t0 < 0.5 and rec.dropped == 200 - QUEUE_MAX


def test_gauge_reading_and_display_kept_without_a_dial(tmp_path):
    """2026-12-17 gauge run: no dial in view, so every frame was 'no_lock' and the force
    column came out empty. The gauge's own verdict must survive, with its display crop.
    (The reader reports a value only after STEADY_FRAMES identical reads; before that the
    raw text is still recorded. The 3.1 N fixture's tenths digit is half in shadow and the
    reader rightly refuses it, so a clean frame is used here.)"""
    import cv2
    from camera import Frame
    from gaugeread import STEADY_FRAMES, GaugeReader
    im = cv2.imread("fixtures/gauge-1.5N-turned-2026-12-18.jpg", 0)
    g = GaugeReader()
    g.lock(im)
    rec = Recorder(tmp_path / "rec", lambda: {**DialMeter().last_detail, **g.last_detail}, lambda: {"test": "G2"})
    for i in range(5):
        f = Frame(i, time.time(), im)
        g.on_frame(f)
        rec.on_frame(f)
    time.sleep(0.5)
    rec.stop()
    chunk = next((tmp_path / "rec").iterdir())
    rows = list(csv.DictReader((chunk / "frames.csv").open()))
    assert len(rows) == 5 and all(r["status"] == "no_lock" and r["gauge_text"].startswith("1.5")
                                  for r in rows)
    assert [r["gauge_N"] for r in rows[STEADY_FRAMES - 1:]] == ["1.5"] * (6 - STEADY_FRAMES)
    assert len(list((chunk / "gauge").glob("*.jpg"))) == 5


def test_idle_is_sampled_but_activity_and_surprises_are_recorded_whole(tmp_path):
    import recorder as R
    from camera import Frame
    import numpy as np
    img = np.zeros((40, 40), np.uint8)
    state = {"active": False, "div": 0.0}
    rec = Recorder(tmp_path / "rec", lambda: {"idx": -1, "div": state["div"]}, lambda: {"active": state["active"]})
    t0 = 1000.0
    rec._last_active = t0 - 60  # idle for a minute (past the active tail, before the deep-idle rate)

    def run(n, start):
        for i in range(n):
            rec.on_frame(Frame(start + i, t0 + (start + i) / 30.0, img))
    run(90, 0)  # 3 s idle: ~1 per second
    idle_kept = rec.written + rec.q.qsize()
    assert 2 <= idle_kept <= 4
    state["div"] = 1.0  # the dial jumps by itself: full rate from here
    run(30, 90)
    assert rec.written + rec.q.qsize() >= idle_kept + 29
    rec.stop()


def test_disk_guard_pauses_images_not_rows(tmp_path, monkeypatch):
    import recorder as R
    from camera import Frame
    import numpy as np
    monkeypatch.setattr(R, "MIN_FREE_GB", 1e9)  # pretend the disk is full
    rec = Recorder(tmp_path / "rec", lambda: {}, lambda: {"active": True})
    for i in range(5):
        rec.on_frame(Frame(i, time.time(), np.zeros((40, 40), np.uint8)))
    time.sleep(0.5)
    rec.stop()
    chunk = next((tmp_path / "rec").iterdir())
    assert len(list(csv.DictReader((chunk / "frames.csv").open()))) == 5
    assert not list((chunk / "dial").glob("*.jpg")) and rec.images_paused


def test_idle_sampling_slows_after_ten_minutes(tmp_path):
    import recorder as R
    rec = R.Recorder.__new__(R.Recorder)
    rec._last_active, rec._last_idle, rec._ref = 0.0, 0.0, (None, None)
    kept = [t for t in range(1, 3601) if rec._wanted(float(t), {}, {"active": False})]
    # 1 a second until 10 min idle, then 1 a minute
    assert len([t for t in kept if t <= R.IDLE_DEEP_AFTER_S]) >= 580
    assert len([t for t in kept if t > R.IDLE_DEEP_AFTER_S + 60]) <= 50


def test_health_says_recording_only_while_frames_are_kept(tmp_path):
    """The status bar's REC reads health()["recording"]: off before any frame, on once frames are
    written, off when they stop arriving for longer than the idle sampling's gap, off when stopped."""
    import numpy as np
    import recorder as R
    rec = Recorder(tmp_path / "rec", lambda: {}, lambda: {"active": True})
    assert rec.health()["recording"] is False

    class F:
        idx, t = 1, time.time()
        gray = np.zeros((16, 16), "uint8")
    rec.on_frame(F())
    for _ in range(50):
        if rec.written:
            break
        time.sleep(0.05)
    assert rec.health()["recording"] is True
    assert rec.recording(now=time.monotonic() + R.RECORDING_FRESH_S + 1) is False  # frames stopped coming
    rec.images_paused = True
    assert rec.recording() is False  # disk nearly full: rows only, no images
    rec.images_paused = False
    rec.stop()
    assert rec.health()["recording"] is False
