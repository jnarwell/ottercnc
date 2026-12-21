"""The real-machine serial path without termios (Windows): grbl imports and the transport opens
through pyserial alone, never touching termios or the POSIX-only exclusive flag."""
import builtins
import sys

import grbl


class FakeSerial:
    def __init__(self):
        self.port = self.baudrate = self.timeout = None
        self.opened = False
        self.dtr = True

    def __setattr__(self, k, v):
        if k == "exclusive":
            raise AssertionError("exclusive is POSIX-only in pyserial")
        object.__setattr__(self, k, v)

    def open(self):
        self.opened = True

    @property
    def fd(self):
        raise AssertionError("no file descriptor on Windows")


def test_serial_transport_builds_without_termios(monkeypatch):
    import serial
    monkeypatch.setattr(serial, "Serial", FakeSerial)
    monkeypatch.setattr(grbl.os, "name", "nt")
    monkeypatch.setitem(sys.modules, "termios", None)  # import termios -> ImportError
    real_import = builtins.__import__

    def no_termios(name, *a, **kw):
        if name == "termios":
            raise ImportError("no termios on Windows")
        return real_import(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", no_termios)
    t = grbl.SerialTransport("COM3")
    assert t.s.opened and t.s.port == "COM3" and t.s.baudrate == 115200
