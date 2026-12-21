"""Every shipped controller transport, frame source and instrument fits its contract."""
import pytest

from camera import CameraFeed, FakeFeed
from dialmeter import DialMeter
from gaugeread import GaugeReader
from grbl import FakeGrbl, SerialTransport
from interfaces import FrameSource, Instrument, Transport
from simgrbl import SimGrbl


@pytest.mark.parametrize("cls", [SerialTransport, FakeGrbl, SimGrbl])
def test_transports(cls):
    missing = [m for m in ("write", "readline", "close") if not callable(getattr(cls, m, None))]
    assert not missing, f"{cls.__name__} lacks {missing}"


def test_live_transports_are_instances():
    assert isinstance(FakeGrbl(), Transport)
    assert isinstance(SimGrbl(), Transport)


@pytest.mark.parametrize("cls", [CameraFeed, FakeFeed])
def test_frame_sources(cls):
    missing = [m for m in ("start", "stop", "subscribe", "latest", "health") if not callable(getattr(cls, m, None))]
    assert not missing, f"{cls.__name__} lacks {missing}"


@pytest.mark.parametrize("cls", [DialMeter, GaugeReader])
def test_instruments(cls):
    assert isinstance(cls(), Instrument), f"{cls.__name__} does not fit Instrument"
