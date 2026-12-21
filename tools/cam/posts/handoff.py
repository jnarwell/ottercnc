"""Handing a posted program to the machine.

save(): write it to a folder the machinist chose: a USB stick or the control's Net Share folder.
He loads and proves it out at the control. This is the only hand-off that is on.

DncSender: drip-feed (DNC) a program to a control that is waiting for it, with XON/XOFF flow
control. It is built and tested but OFF: it refuses unless the machine's own setting
`dnc_enabled` is true, a setting that starts false and only a person turns on. It is given its
transport (anything with write(bytes) and read(n) -> bytes); nothing here opens a port.
"""
from __future__ import annotations

import os
import re
import tempfile
import time
from pathlib import Path

NAME_RE = re.compile(r"^O\d{5}\.(nc|NC)$")
XON, XOFF = b"\x11", b"\x13"


class HandoffError(ValueError):
    pass


class DncDisabled(HandoffError):
    """Streaming is off for this machine (the safe default)."""


def save(text: str, folder: str | Path, filename: str, overwrite: bool = False) -> Path:
    """Write text as folder/filename. Refuses a folder that is not there (an unplugged stick
    must not silently become a new folder), a name that is not O#####.nc, and replacing a file
    unless overwrite is True."""
    if not NAME_RE.match(filename):
        raise HandoffError(f"file name must look like O01234.nc, not {filename!r}")
    if not text.startswith("%") or not text.rstrip().endswith("%"):
        raise HandoffError("not a complete program (it must start and end with %)")
    d = Path(str(folder)).expanduser()
    if not str(folder).strip() or not d.is_dir():
        raise HandoffError(f"folder not found: {folder} (is the USB stick or Net Share mounted?)")
    if not os.access(d, os.W_OK):
        raise HandoffError(f"cannot write to {folder}")
    out = d / filename
    if out.exists() and not overwrite:
        raise HandoffError(f"{filename} is already there")
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".otter-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", newline="\r\n") as f:  # CRLF: what Haas writes to USB itself
            f.write(text)
        os.replace(tmp, out)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return out


class DncSender:
    """Send a program line by line, pausing on XOFF until XON. Refuses while disabled."""

    def __init__(self, transport, enabled: bool, *, xoff_timeout_s: float = 30.0,
                 clock=time.monotonic, sleep=time.sleep) -> None:
        self.transport, self.enabled = transport, bool(enabled)
        self.xoff_timeout_s, self.clock, self.sleep = xoff_timeout_s, clock, sleep
        self.sent_lines = 0

    def send(self, text: str) -> int:
        if not self.enabled:
            raise DncDisabled("streaming to this machine is off: turn on DNC in the machine's settings first")
        if self.transport is None:
            raise HandoffError("no DNC connection is set up for this machine")
        if not text.startswith("%") or not text.rstrip().endswith("%"):
            raise HandoffError("not a complete program (it must start and end with %)")
        for line in text.splitlines():
            self._wait_xon()
            self.transport.write(line.encode("ascii") + b"\r\n")
            self.sent_lines += 1
        return self.sent_lines

    def _wait_xon(self) -> None:
        got = self.transport.read(64) or b""
        if XOFF not in got or got.rfind(XON) > got.rfind(XOFF):
            return
        end = self.clock() + self.xoff_timeout_s
        while self.clock() < end:
            got = self.transport.read(64) or b""
            if XON in got:
                return
            self.sleep(0.05)
        raise HandoffError("the control held the transfer (XOFF) and did not resume")
