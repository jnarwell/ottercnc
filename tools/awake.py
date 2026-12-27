"""Keep the computer awake while the machine is busy.

A computer that sleeps mid-job stops sending: a Grbl router runs out the moves it holds and stands
still with the spindle turning in the stock. MachineService holds this from _begin to _end, so it
covers jobs (paused ones too), tests, homing and jogs. The display may still turn off.

  macOS    two IOKit power assertions (idle sleep; system sleep, which macOS honours on mains power)
  Windows  a power request (PowerSetRequest, SystemRequired)
  Linux    systemd-inhibit, where there is one; it ends with this process

It cannot stop a sleep the person asks for: a closed lid, Sleep in the menu, an empty battery.
Nothing here raises: failing to stay awake must never stop, or refuse, a move.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import shutil
import subprocess
import sys

NAME = "OtterCNC is running the machine"


class _Mac:
    KINDS = ("PreventUserIdleSystemSleep", "PreventSystemSleep")

    def __init__(self) -> None:
        cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))
        self.io = ctypes.CDLL(ctypes.util.find_library("IOKit"))
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        self.io.IOPMAssertionCreateWithName.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                                        ctypes.POINTER(ctypes.c_uint32)]
        self.io.IOPMAssertionRelease.argtypes = [ctypes.c_uint32]
        utf8 = 0x08000100
        self.kinds = [cf.CFStringCreateWithCString(None, k.encode(), utf8) for k in self.KINDS]
        self.name = cf.CFStringCreateWithCString(None, NAME.encode(), utf8)
        self.ids: list[int] = []

    def on(self) -> bool:
        for k in self.kinds:
            i = ctypes.c_uint32(0)
            if self.io.IOPMAssertionCreateWithName(k, 255, self.name, ctypes.byref(i)) == 0:
                self.ids.append(i.value)
        return bool(self.ids)

    def off(self) -> None:
        while self.ids:
            self.io.IOPMAssertionRelease(self.ids.pop())


class _Windows:
    SYSTEM_REQUIRED = 1  # PowerRequestSystemRequired

    def __init__(self) -> None:
        class Reason(ctypes.Structure):  # REASON_CONTEXT with a simple string
            _fields_ = [("Version", ctypes.c_ulong), ("Flags", ctypes.c_ulong), ("Text", ctypes.c_wchar_p),
                        ("_union_rest", ctypes.c_byte * 24)]
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.PowerCreateRequest.restype = ctypes.c_void_p
        k.PowerCreateRequest.argtypes = [ctypes.c_void_p]
        k.PowerSetRequest.argtypes = k.PowerClearRequest.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.reason = Reason(0, 1, NAME)
        self.h = k.PowerCreateRequest(ctypes.byref(self.reason))
        if self.h in (None, ctypes.c_void_p(-1).value):
            raise OSError("PowerCreateRequest failed")

    def on(self) -> bool:
        return bool(self.k.PowerSetRequest(self.h, self.SYSTEM_REQUIRED))

    def off(self) -> None:
        self.k.PowerClearRequest(self.h, self.SYSTEM_REQUIRED)


class _Linux:
    def __init__(self) -> None:
        self.exe = shutil.which("systemd-inhibit")
        if self.exe is None:
            raise OSError("no systemd-inhibit")
        self.p: subprocess.Popen | None = None

    def on(self) -> bool:
        # `cat` ends when our end of the pipe closes, so a crash here cannot leave the block behind
        self.p = subprocess.Popen([self.exe, "--what=idle:sleep", "--who=OtterCNC", f"--why={NAME}", "cat"],
                                  stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True

    def off(self) -> None:
        p, self.p = self.p, None
        if p is not None:
            p.stdin.close()
            p.wait(timeout=5)


def _backend():
    return {"darwin": _Mac, "win32": _Windows}.get(sys.platform, _Linux)()


class Awake:
    """on() and off() in pairs, one at a time (the service's own lock sees to that)."""

    def __init__(self, backend=_backend) -> None:
        self._make, self._b, self.held = backend, None, False

    def on(self) -> None:
        try:
            if self._b is None:
                self._b = self._make()
            self.held = self._b.on()
        except Exception:  # noqa: BLE001 - see the module docstring
            self.held = False

    def off(self) -> None:
        try:
            if self._b is not None:
                self._b.off()
        except Exception:  # noqa: BLE001
            pass
        self.held = False
