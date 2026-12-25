"""Audio capture: device choice, continuous segment recording with time anchors, analysis
that can be slow without costing a single recorded sample, reconnect after a drop."""
import csv
import sys
import time

import numpy as np
import pytest

import acoustic as ac
import audio
from audio import AudioFeed, FfmpegAudio, fit_anchors, parse_devices, pick_device, read_segment

LISTING = """[AVFoundation indev @ 0x1] AVFoundation video devices:
[AVFoundation indev @ 0x1] [0] FaceTime HD Camera
[AVFoundation indev @ 0x1] [1] USB Camera
[AVFoundation indev @ 0x1] AVFoundation audio devices:
[AVFoundation indev @ 0x1] [0] James’s iPhone (3) Microphone
[AVFoundation indev @ 0x1] [1] MacBook Pro Microphone
[AVFoundation indev @ 0x1] [2] USB Camera Microphone
"""


def test_parse_lists_only_audio_devices():
    assert parse_devices(LISTING) == [("0", "James’s iPhone (3) Microphone"), ("1", "MacBook Pro Microphone"),
                                      ("2", "USB Camera Microphone")]


@pytest.mark.parametrize("pref,want", [("USB, iPhone, MacBook", "2"), ("iPhone, MacBook", "0"),
                                       ("Webcam, MacBook", "1"), ("Nothing", None)])
def test_preference_list_first_present_wins(pref, want):
    got = pick_device(parse_devices(LISTING), pref)
    assert (got[0] if got else None) == want


def tone_blocks(seconds, f=333.0, amp=0.2):
    n = int(seconds * audio.FS)
    x = (amp * np.sin(2 * np.pi * f * np.arange(n) / audio.FS) * 32767).astype(np.int16)
    return [x[i:i + audio.BLOCK] for i in range(0, n, audio.BLOCK)]


def feed_blocks(feed, blocks, t0=1_000_000.0, delay=0.004):
    n = 0
    for b in blocks:
        n += len(b)
        feed.publish(b, t0 + n / audio.FS + delay)


def wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def segments(d):
    return sorted(p for p in d.iterdir() if p.suffix in (".wav", ".flac"))


def test_records_every_sample_with_anchors(tmp_path):
    feed = AudioFeed(flac=False)
    feed.start(tmp_path)
    blocks = tone_blocks(2.0)
    feed_blocks(feed, blocks)
    feed.stop()
    segs = segments(tmp_path)
    assert len(segs) == 1
    x = read_segment(segs[0])
    assert len(x) == sum(len(b) for b in blocks)
    rows = list(csv.DictReader(open(segs[0].with_suffix(".anchors.csv"))))
    assert len(rows) >= 3
    t0, rate = fit_anchors([int(r["sample"]) for r in rows], [float(r["t"]) for r in rows])
    assert t0 == pytest.approx(1_000_000.0 + 0.004, abs=0.002)


def test_slow_analysis_never_costs_a_recorded_sample(tmp_path, monkeypatch):
    real = ac.features

    def slow(*a, **k):
        time.sleep(0.3)
        return real(*a, **k)
    monkeypatch.setattr(audio.acoustic, "features", slow)
    feed = AudioFeed(flac=False)
    feed.start(tmp_path)
    blocks = tone_blocks(3.0)
    feed_blocks(feed, blocks)  # 3 s of audio in a burst: analysis can do ~1 window meanwhile
    feed.stop()
    assert len(read_segment(segments(tmp_path)[0])) == sum(len(b) for b in blocks)
    assert feed.health()["dropped_blocks"] == 0


def test_segments_roll_over_and_a_gap_starts_a_new_one(tmp_path, monkeypatch):
    monkeypatch.setattr(audio, "SEGMENT_S", 1.0)
    feed = AudioFeed(flac=False)
    feed.start(tmp_path)
    feed_blocks(feed, tone_blocks(2.5))
    feed.new_segment()  # the device dropped and came back
    feed_blocks(feed, tone_blocks(0.5), t0=1_000_010.0)
    feed.stop()
    lens = [len(read_segment(p)) for p in segments(tmp_path)]
    assert lens == [48000, 48000, 24000, 24000]


def test_flac_segments_are_lossless(tmp_path):
    feed = AudioFeed(flac=True)
    feed.start(tmp_path)
    blocks = tone_blocks(1.0)
    feed_blocks(feed, blocks)
    feed.stop()
    assert wait(lambda: [p.suffix for p in segments(tmp_path)] == [".flac"])
    assert np.array_equal(read_segment(segments(tmp_path)[0]), np.concatenate(blocks))


def test_live_features_and_spectrum(tmp_path):
    feed = AudioFeed(flutes=2)
    feed.start(None)  # no recording
    t = time.time()
    x = np.zeros(audio.FS, np.float64)
    f_sp = 166.7
    tt = np.arange(len(x)) / audio.FS
    for k in range(1, 6):
        x += 0.1 / k * np.sin(2 * np.pi * 2 * k * f_sp * tt)
    blocks = (x * 32767).astype(np.int16)
    for i in range(0, len(blocks), audio.BLOCK):
        feed.publish(blocks[i:i + audio.BLOCK], t)
    assert wait(lambda: (feed.latest() or {}).get("spindle_hz") is not None)
    f = feed.latest()
    assert f["spindle_hz"] == pytest.approx(f_sp, rel=0.005)
    sp = feed.spectrum()
    assert len(sp["db"]) == len(sp["f"]) == ac.SPEC_BINS
    h = feed.health()
    assert h["level_db"] > -40 and h["recording"] is None
    feed.stop()


def test_fit_anchors_recovers_offset_and_drift_from_jittery_arrivals():
    rng = np.random.default_rng(3)
    n = np.arange(0, 48000 * 300, 24000)
    true_t0, ppm = 5000.0, 40e-6
    t = true_t0 + n / 48000 * (1 + ppm) + 0.002 + rng.exponential(0.006, len(n))
    t0, rate = fit_anchors(n, t)
    # worst point error over 5 minutes, vs the true (delay 2 ms included) timeline
    err = np.abs((t0 + n / rate) - (true_t0 + 0.002 + n / 48000 * (1 + ppm)))
    assert err.max() < 0.003


def test_ffmpeg_source_reconnects_after_the_device_drops(tmp_path, monkeypatch):
    """A fake 'ffmpeg' that streams 0.3 s of samples and exits: the watchdog reopens it and
    every reopen starts a new segment (sample counts stay true within a segment)."""
    monkeypatch.setattr(audio, "RETRY_S", 0.2)
    script = ("import sys,time\n"
              "for _ in range(30):\n"
              "    sys.stdout.buffer.write(b'\\x01\\x00'*480); sys.stdout.flush(); time.sleep(0.01)\n")
    feed = FfmpegAudio(device="9", flac=False)
    monkeypatch.setattr(feed, "command", lambda: [sys.executable, "-c", script])
    feed.start(tmp_path)
    assert wait(lambda: feed.reconnects >= 3, 10)
    feed.stop()
    segs = segments(tmp_path)
    assert len(segs) >= 3
    assert all(len(read_segment(p)) == 14400 for p in segs[:2])


def test_no_device_says_so_and_keeps_looking(monkeypatch):
    monkeypatch.setattr(audio, "RETRY_S", 0.1)
    monkeypatch.setattr(audio, "find_audio_device", lambda name: None)
    feed = FfmpegAudio(name="USB")
    feed.start(None)
    h = feed.health()
    assert not h["running"] and "no microphone matching" in h["error"]
    feed.stop()


# ------------------------------------------------------------ CoreAudio source (fake sounddevice)
class FakeSD:
    """sounddevice stand-in: devices can come and go; a stream calls back every 10 ms with
    CoreAudio-like times (ADC time 11 ms before 'now' on a stream clock offset from wall)."""

    def __init__(self, devices):
        self.devices = devices
        self.streams = []
        self.kill = False
        self.overflow_at = None

    def query_devices(self):
        return [{"name": n, "max_input_channels": c} for n, c in self.devices]

    def _terminate(self):
        pass

    def _initialize(self):
        pass

    def InputStream(self, device, samplerate, channels, dtype, blocksize, callback, latency):
        sd = self

        class TI:
            def __init__(self, now):
                self.currentTime = now - 500.0  # stream clock = wall - 500 s
                self.inputBufferAdcTime = self.currentTime - 0.011

        class St:
            def __init__(self):
                self.alive = True
                self.n = 0

            def start(self):
                def run():
                    while self.alive and not sd.kill:
                        flag = type("S", (), {"input_overflow": sd.overflow_at == self.n})()
                        callback(np.full((blocksize, 1), 7, np.int16), blocksize, TI(time.time()), flag)
                        self.n += 1
                        time.sleep(blocksize / samplerate)
                threading.Thread(target=run, daemon=True).start()

            def abort(self):
                self.alive = False

            def close(self):
                self.alive = False
        st = St()
        self.streams.append((device, st))
        return st


import threading  # noqa: E402


def test_coreaudio_picks_by_preference_and_stamps_adc_time(tmp_path):
    sd = FakeSD([("MacBook Pro Speakers", 0), ("MacBook Pro Microphone", 1), ("USB Camera Microphone", 1)])
    mic = audio.CoreAudioMic(name="USB, MacBook", sd=sd, flac=False)
    t0 = time.time()
    mic.start(tmp_path)
    assert wait(lambda: mic.samples >= 4800)
    mic.stop()
    assert mic.dev_name == "USB Camera Microphone" and sd.streams[0][0] == 2
    seg = segments(tmp_path)[0]
    n, t = audio.load_anchors(seg.with_suffix(".anchors.csv"))
    a, rate = fit_anchors(n, t)
    # block end = ADC time of its first sample + 10 ms: the timeline starts ~11 ms before arrival
    assert t0 - 0.05 < a < t0 + 0.2


def test_coreaudio_reopens_a_device_that_stops_and_starts_a_new_segment(tmp_path, monkeypatch):
    monkeypatch.setattr(audio, "RETRY_S", 0.2)
    monkeypatch.setattr(audio, "STALL_S", 0.3)
    sd = FakeSD([("MacBook Pro Microphone", 1)])
    mic = audio.CoreAudioMic(name="MacBook", sd=sd, flac=False)
    mic.start(tmp_path)
    assert wait(lambda: mic.samples >= 2400)
    sd.kill = True  # unplugged: callbacks stop
    assert wait(lambda: mic.stalls >= 1, 5)
    sd.kill = False
    assert wait(lambda: mic.reconnects >= 1 and mic.running, 5)
    assert wait(lambda: len(sd.streams) >= 2 and mic.samples >= 7200, 5)
    mic.stop()
    assert len(segments(tmp_path)) >= 2


def test_coreaudio_overflow_starts_a_new_segment(tmp_path):
    sd = FakeSD([("MacBook Pro Microphone", 1)])
    sd.overflow_at = 20
    mic = audio.CoreAudioMic(name="MacBook", sd=sd, flac=False)
    mic.start(tmp_path)
    assert wait(lambda: mic.samples >= 480 * 40)
    mic.stop()
    assert mic.overflows == 1 and len(segments(tmp_path)) == 2
    assert len(read_segment(segments(tmp_path)[0])) == 480 * 20


def test_coreaudio_without_a_matching_device_says_so():
    sd = FakeSD([("MacBook Pro Microphone", 1)])
    mic = audio.CoreAudioMic(name="USB", sd=sd)
    mic.start(None)
    h = mic.health()
    mic.stop()
    assert not h["running"] and "no microphone matching" in h["error"]


def test_retain_removes_only_ledger_segments_oldest_first(tmp_path):
    import audio
    d = tmp_path / "rec" / "audio"; d.mkdir(parents=True)
    old_unlisted = d / "audio-20200101-000000-000.wav"; old_unlisted.write_bytes(b"x" * 500)
    ledger = tmp_path / "kept.txt"
    paths = []
    for i in range(5):
        p = d / f"audio-2026122{i}-000000-000.wav"; p.write_bytes(b"x" * 400)
        p.with_suffix(".anchors.csv").write_text("sample,t\n")
        paths.append(p)
        audio.retain(ledger, p, keep_bytes=1000)
    left = sorted(x.name for x in d.glob("*.wav"))
    assert old_unlisted.exists()                      # never listed, never touched
    assert [p.name for p in paths[-2:]] == [x for x in left if x != old_unlisted.name]
    assert not paths[0].with_suffix(".anchors.csv").exists()
    assert len(ledger.read_text().split()) == 2
