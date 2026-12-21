"""The contracts the rest of the code relies on (PLATFORM.md, phase 0).

Each is a structural Protocol: a class satisfies it by having the methods, no inheritance.
test_interfaces.py checks every concrete class we ship against these, so a new controller,
simulator or instrument either fits or fails a test, rather than failing on the machine.

    Transport   bytes to/from a controller: SerialTransport (real), FakeGrbl, SimGrbl (sim)
    FrameSource camera frames to subscribers: CameraFeed (real), FakeFeed (sim)
    Instrument  turns frames into readings: DialMeter (dial), GaugeReader (force display)
"""
from __future__ import annotations

from typing import Any, Callable, Protocol, runtime_checkable


@runtime_checkable
class Transport(Protocol):
    """A controller's byte stream. Adapters (GrblLink today) speak the dialect on top."""

    def write(self, data: bytes) -> None: ...
    def readline(self) -> bytes: ...
    def close(self) -> None: ...


@runtime_checkable
class FrameSource(Protocol):
    """Publishes frames (gray image + monotonic time) to every subscriber."""

    def start(self, record_dir: Any = None) -> None: ...
    def stop(self) -> None: ...
    def subscribe(self, cb: Callable[[Any], None]) -> None: ...
    def latest(self) -> Any: ...
    def health(self) -> dict: ...


@runtime_checkable
class Instrument(Protocol):
    """Reads one quantity from frames.

    lock(gray)         find the instrument in a frame (raises if it cannot)
    on_frame(frame)    called for every frame; returns a sample or None; never raises
    latest()           the last sample, or None
    read(after, ...)   a settled value from frames taken after `after` (monotonic s)
    """

    def lock(self, gray: Any) -> Any: ...
    def on_frame(self, f: Any) -> Any: ...
    def latest(self) -> Any: ...
    def read(self, after: float, *args: Any, **kw: Any) -> Any: ...
