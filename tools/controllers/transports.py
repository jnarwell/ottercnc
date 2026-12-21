"""Network transports for Grbl-family controllers (FluidNC, grblHAL networking plugin).

Same interface as grbl.SerialTransport: write(bytes), readline() -> bytes ("" on timeout),
close(). Both reassemble lines across reads: TCP segments and WebSocket frames split lines
anywhere, and a status report cut in two must not be parsed as two bad lines.
Minimal RFC 6455 client written for this (stdlib only).
"""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import struct
import threading

CONTROL_PREFIXES = ("currentID:", "CURRENT_ID:", "activeID:", "ACTIVE_ID:", "PING")
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class _Lines:
    def __init__(self) -> None:
        self.buf = bytearray()

    def add(self, data: bytes) -> None:
        self.buf += data

    def pop(self) -> bytes | None:
        i = self.buf.find(b"\n")
        if i < 0:
            return None
        line = bytes(self.buf[:i + 1])
        del self.buf[:i + 1]
        return line


class TcpTransport:
    """Raw TCP / telnet (FluidNC port 23). Telnet option bytes (IAC ...) are stripped."""

    def __init__(self, host: str, port: int = 23, timeout: float = 5.0) -> None:
        self.s = socket.create_connection((host, port), timeout=timeout)
        self.s.settimeout(0.05)
        self._lines = _Lines()
        self._wlock = threading.Lock()

    def write(self, data: bytes) -> None:
        with self._wlock:
            self.s.sendall(data)

    @staticmethod
    def _strip_telnet(data: bytes) -> bytes:
        out, i = bytearray(), 0
        while i < len(data):
            if data[i] == 0xFF and i + 1 < len(data):
                cmd = data[i + 1]
                if cmd == 0xFF:
                    out.append(0xFF)
                    i += 2
                elif cmd in (0xFB, 0xFC, 0xFD, 0xFE):
                    i += 3
                else:
                    i += 2
                continue
            out.append(data[i])
            i += 1
        return bytes(out)

    def readline(self) -> bytes:
        line = self._lines.pop()
        if line is not None:
            return line
        try:
            data = self.s.recv(4096)
        except (socket.timeout, BlockingIOError):
            return b""
        if not data:
            raise ConnectionError("controller closed the connection")
        self._lines.add(self._strip_telnet(data))
        return self._lines.pop() or b""

    def close(self) -> None:
        self.s.close()


def ws_accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()


def ws_frame(payload: bytes, opcode: int = 0x2, mask: bool = True) -> bytes:
    head = bytearray([0x80 | opcode])
    n = len(payload)
    mbit = 0x80 if mask else 0
    if n < 126:
        head.append(mbit | n)
    elif n < 65536:
        head += bytes([mbit | 126]) + struct.pack(">H", n)
    else:
        head += bytes([mbit | 127]) + struct.pack(">Q", n)
    if not mask:
        return bytes(head) + payload
    key = os.urandom(4)
    return bytes(head) + key + bytes(b ^ key[i % 4] for i, b in enumerate(payload))


def ws_read_frame(recv_exact) -> tuple[int, bytes]:
    b0, b1 = recv_exact(2)
    opcode, n = b0 & 0x0F, b1 & 0x7F
    if n == 126:
        n = struct.unpack(">H", recv_exact(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", recv_exact(8))[0]
    key = recv_exact(4) if b1 & 0x80 else None
    data = recv_exact(n) if n else b""
    if key:
        data = bytes(b ^ key[i % 4] for i, b in enumerate(data))
    return opcode, data


class WebSocketTransport:
    """FluidNC WebUI WebSocket (port 81 on older builds, the HTTP port on newer ones).
    Controller output arrives as binary frames; text frames are WebUI control messages
    (client id, PING) and are kept in `control`, not passed on as controller lines."""

    def __init__(self, host: str, port: int = 81, path: str = "/", timeout: float = 5.0) -> None:
        self.s = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
               "Sec-WebSocket-Protocol: arduino\r\n\r\n")
        self.s.sendall(req.encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.s.recv(1024)
            if not chunk:
                raise ConnectionError("WebSocket handshake: connection closed")
            resp += chunk
        head, _, rest = resp.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError(f"WebSocket handshake refused: {head.splitlines()[0]!r}")
        if ws_accept(key).encode() not in head:
            raise ConnectionError("WebSocket handshake: bad Sec-WebSocket-Accept")
        self._pending = bytearray(rest)
        self._lines = _Lines()
        self.control: list[str] = []
        self.s.settimeout(0.05)
        self._wlock = threading.Lock()
        self.closed = False

    def _recv_exact(self, n: int) -> bytes:
        out = bytearray()
        while len(out) < n:
            if self._pending:
                take = min(n - len(out), len(self._pending))
                out += self._pending[:take]
                del self._pending[:take]
                continue
            self.s.settimeout(5.0)
            chunk = self.s.recv(n - len(out))
            if not chunk:
                raise ConnectionError("WebSocket closed")
            out += chunk
        return bytes(out)

    def write(self, data: bytes) -> None:
        with self._wlock:
            self.s.sendall(ws_frame(data, 0x2))

    def readline(self) -> bytes:
        line = self._lines.pop()
        if line is not None:
            return line
        if not self._pending:
            self.s.settimeout(0.05)
            try:
                chunk = self.s.recv(4096)
            except (socket.timeout, BlockingIOError):
                return b""
            if not chunk:
                raise ConnectionError("WebSocket closed")
            self._pending += chunk
        opcode, data = ws_read_frame(self._recv_exact)
        if opcode == 0x8:
            self.closed = True
            raise ConnectionError("WebSocket closed by the controller")
        if opcode == 0x9:
            with self._wlock:
                self.s.sendall(ws_frame(data, 0xA))
            return b""
        if opcode == 0x1:
            text = data.decode(errors="replace").strip()
            if text.startswith(CONTROL_PREFIXES):
                self.control.append(text)
                return b""
        self._lines.add(data)
        return self._lines.pop() or b""

    def close(self) -> None:
        try:
            with self._wlock:
                self.s.sendall(ws_frame(b"", 0x8))
        except OSError:
            pass
        self.s.close()
