"""Minimal WebSocket (RFC 6455) for text messages, standard library only.

Written from RFC 6455: handshake (section 4: Sec-WebSocket-Key + the GUID, SHA-1, base64),
framing (section 5.2: FIN, opcode, MASK, 7/16/64-bit lengths; clients mask, servers do not),
control frames (ping/pong/close, section 5.5), fragmentation (continuation frames). Messages over
MAX_MESSAGE bytes are refused with close code 1009.
"""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import ssl
import struct
import threading
from typing import Dict, Optional, Tuple

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 8 * 1024 * 1024
OP_CONT, OP_TEXT, OP_BIN, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class WSClosed(ConnectionError):
    def __init__(self, code: int = 1000, reason: str = "") -> None:
        super().__init__(f"websocket closed ({code}) {reason}".strip())
        self.code, self.reason = code, reason


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def read_http_head(sock: socket.socket, limit: int = 16384) -> Tuple[str, Dict[str, str], bytes]:
    """(request/status line, lower-case headers, bytes already read past the head)."""
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise WSClosed(1006, "connection closed during handshake")
        buf += chunk
        if len(buf) > limit:
            raise WSClosed(1009, "handshake too large")
    head, _, rest = buf.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    hdrs = {}
    for ln in lines[1:]:
        k, _, v = ln.partition(":")
        hdrs[k.strip().lower()] = v.strip()
    return lines[0], hdrs, rest


def server_handshake_response(hdrs: Dict[str, str]) -> Optional[bytes]:
    if hdrs.get("upgrade", "").lower() != "websocket" or "sec-websocket-key" not in hdrs:
        return None
    return ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_key(hdrs['sec-websocket-key'])}\r\n\r\n").encode()


class WebSocket:
    """One connection. send_text is thread-safe; recv_text is for one reader thread."""

    def __init__(self, sock: socket.socket, is_client: bool, pending: bytes = b"") -> None:
        self.sock = sock
        self.is_client = is_client
        self._buf = pending
        self._wlock = threading.Lock()
        self.closed = False

    # ---- low level
    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                self.closed = True
                raise WSClosed(1006, "connection lost")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _send_frame(self, op: int, payload: bytes) -> None:
        head = bytes([0x80 | op])
        n = len(payload)
        mask_bit = 0x80 if self.is_client else 0
        if n < 126:
            head += bytes([mask_bit | n])
        elif n < 65536:
            head += bytes([mask_bit | 126]) + struct.pack("!H", n)
        else:
            head += bytes([mask_bit | 127]) + struct.pack("!Q", n)
        if self.is_client:
            mask = os.urandom(4)
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            head += mask
        with self._wlock:
            if self.closed and op != OP_CLOSE:
                raise WSClosed(1006, "already closed")
            self.sock.sendall(head + payload)

    def _recv_frame(self) -> Tuple[bool, int, bytes]:
        b0, b1 = self._recv_exact(2)
        fin, op = bool(b0 & 0x80), b0 & 0x0F
        masked, n = bool(b1 & 0x80), b1 & 0x7F
        if n == 126:
            n = struct.unpack("!H", self._recv_exact(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", self._recv_exact(8))[0]
        if n > MAX_MESSAGE:
            self.close(1009, "message too big")
            raise WSClosed(1009, "message too big")
        mask = self._recv_exact(4) if masked else None
        data = self._recv_exact(n)
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return fin, op, data

    # ---- messages
    def send_text(self, text: str) -> None:
        self._send_frame(OP_TEXT, text.encode("utf-8"))

    def recv_text(self) -> str:
        parts, total = [], 0
        while True:
            fin, op, data = self._recv_frame()
            if op == OP_PING:
                self._send_frame(OP_PONG, data)
                continue
            if op == OP_PONG:
                continue
            if op == OP_CLOSE:
                code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else 1005
                reason = data[2:].decode("utf-8", "replace")
                try:
                    self._send_frame(OP_CLOSE, data[:2])
                except OSError:
                    pass
                self.closed = True
                raise WSClosed(code, reason)
            if op in (OP_TEXT, OP_BIN, OP_CONT):
                parts.append(data)
                total += len(data)
                if total > MAX_MESSAGE:
                    self.close(1009, "message too big")
                    raise WSClosed(1009, "message too big")
                if fin:
                    return b"".join(parts).decode("utf-8", "replace")

    def ping(self) -> None:
        self._send_frame(OP_PING, b"studio")

    def close(self, code: int = 1000, reason: str = "") -> None:
        if self.closed:
            return
        try:
            self._send_frame(OP_CLOSE, struct.pack("!H", code) + reason.encode()[:120])
        except OSError:
            pass
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass


def connect(host: str, port: int, path: str = "/ws", timeout: float = 5.0,
            tls: Optional[ssl.SSLContext] = None) -> WebSocket:
    sock = socket.create_connection((host, port), timeout=timeout)
    if tls is not None:
        sock = tls.wrap_socket(sock, server_hostname=host)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
                  f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    status, hdrs, rest = read_http_head(sock)
    if " 101 " not in status + " " or hdrs.get("sec-websocket-accept") != accept_key(key):
        sock.close()
        raise WSClosed(1002, f"handshake refused: {status}")
    return WebSocket(sock, is_client=True, pending=rest)
