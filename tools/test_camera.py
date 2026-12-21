"""CameraFeed re-finds the phone by itself when it disappears and comes back."""
import sys
import time

import camera


def _frames_cmd(n_frames: int):
    # stands in for ffmpeg: n grey 4x4 frames on stdout, then exits (= phone dropped)
    return [sys.executable, "-c",
            f"import sys,time\nfor _ in range({n_frames}):\n sys.stdout.buffer.write(bytes(16)); sys.stdout.flush(); time.sleep(0.02)"]


def test_reconnects_when_phone_returns(monkeypatch):
    present = {"dev": None}
    monkeypatch.setattr(camera, "find_device", lambda name=camera.DEVICE_NAME: present["dev"])
    monkeypatch.setattr(camera, "RETRY_S", 0.1)
    cam = camera.CameraFeed(size=(4, 4))
    monkeypatch.setattr(cam, "command", lambda: _frames_cmd(5))
    cam.start()
    try:
        assert "no camera matching 'iPhone'" in cam.error and not cam.running
        present["dev"] = "3"  # phone offered again
        t0 = time.time()
        while cam.latest() is None and time.time() - t0 < 3:
            time.sleep(0.05)
        assert cam.latest() is not None and cam.reconnects >= 1
        first = cam.reconnects
        t0 = time.time()  # ffmpeg exits after 5 frames (drop): it must come back again
        while cam.reconnects == first and time.time() - t0 < 3:
            time.sleep(0.05)
        assert cam.reconnects > first
    finally:
        cam.stop()
    n = cam.reconnects
    time.sleep(0.4)
    assert cam.reconnects == n  # stop() really stops the retries


LISTING = """[AVFoundation indev @ 0x1] AVFoundation video devices:
[AVFoundation indev @ 0x1] [0] FaceTime HD Camera
[AVFoundation indev @ 0x1] [1] Owner's iPhone (3) Camera
[AVFoundation indev @ 0x1] [2] Owner's iPhone (3) Desk View Camera
[AVFoundation indev @ 0x1] [3] USB Camera
[AVFoundation indev @ 0x1] [4] Capture screen 0
[AVFoundation indev @ 0x1] AVFoundation audio devices:
[AVFoundation indev @ 0x1] [0] USB Camera Microphone
"""


def _listing(monkeypatch, text):
    class R:
        stderr = text
    monkeypatch.setattr(camera.subprocess, "run", lambda *a, **k: R())


def test_first_preferred_camera_present_wins(monkeypatch):
    _listing(monkeypatch, LISTING)
    assert camera.find_device("USB Camera, iPhone") == "3"
    assert camera.find_device("Logitech, iPhone") == "1"  # first choice absent: fall back
    assert camera.find_device("Logitech") is None
    assert camera.find_device("iPhone") == "1"  # never the Desk View crop


def test_camera_name_is_configurable_and_named_in_the_error(monkeypatch):
    monkeypatch.setattr(camera, "find_device", lambda name=camera.DEVICE_NAME: None)
    cam = camera.CameraFeed(size=(4, 4), name="USB Camera, iPhone")
    assert cam.name == "USB Camera, iPhone"
    assert cam._open() is False and "USB Camera, iPhone" in cam.error


C270_MODES = """[avfoundation @ 0x1] Selected video size (1920x1080) is not supported by the device.
[avfoundation @ 0x1] Supported modes:
[avfoundation @ 0x1]   160x120@[30.000030 30.000030]fps
[avfoundation @ 0x1]   1280x720@[30.000030 30.000030]fps
[avfoundation @ 0x1]   1280x720@[10.000000 10.000000]fps
[avfoundation @ 0x1]   960x720@[30.000030 30.000030]fps
[avfoundation @ 0x1]   1600x896@[15.000000 15.000000]fps
"""


def test_size_follows_the_camera_found(monkeypatch):
    """C270 webcam (2026-12-19) tops out at 1280x720@30; the phone gives 1920x1080."""
    class R:
        stderr = C270_MODES
    monkeypatch.setattr(camera.subprocess, "run", lambda *a, **k: R())
    assert camera.best_size("0", (1920, 1080), 30) == (1280, 720)  # 1600x896 is only 15 fps

    class OK:
        stderr = "Stream #0:0: Video: rawvideo, nv12, 1920x1080"  # asked size accepted: no list
    monkeypatch.setattr(camera.subprocess, "run", lambda *a, **k: OK())
    assert camera.best_size("2", (1920, 1080), 30) == (1920, 1080)
