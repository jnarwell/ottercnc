"""A small WebSocket client (RFC 6455, text messages) for talking to network controllers
(studio-bridge for LinuxCNC; FluidNC later). Standard library only.

Studio's own implementation (Apache-2.0 layer): written from RFC 6455 sections 4 (opening
handshake), 5.2 (base framing: clients mask every frame), 5.5 (ping/pong/close). TLS is optional;
with `fingerprint` the server certificate is pinned by its SHA-256 (trust on first use at
pairing) instead of a CA, since a bridge on a shop network has no public certificate.
"""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import ssl
import struct
import threading

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 16 * 1024 * 1024


class WSError(ConnectionError):
    def __init__(self, msg: str, code: int = 1006) -> None:
        super().__init__(msg)
        self.code = code


def _accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def tls_context_pinned() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # replaced by the fingerprint check in connect()
    return ctx


class Client:
    def __init__(self, sock: socket.socket, pending: bytes = b"") -> None:
        self.sock = sock
        self._buf = pending
        self._w = threading.Lock()
        self.closed = False

    def _exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            c = self.sock.recv(max(65536, n - len(self._buf)))
            if not c:
                self.closed = True
                raise WSError("connection lost")
            self._buf += c
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _send(self, op: int, data: bytes) -> None:
        n = len(data)
        head = bytes([0x80 | op])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack("!Q", n)
        mask = os.urandom(4)
        body = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        with self._w:
            if self.closed:
                raise WSError("closed")
            self.sock.sendall(head + mask + body)

    def send(self, text: str) -> None:
        self._send(0x1, text.encode())

    def recv(self) -> str:
        parts = []
        size = 0
        while True:
            b0, b1 = self._exact(2)
            op, n = b0 & 0x0F, b1 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._exact(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._exact(8))[0]
            if n > MAX_MESSAGE:
                raise WSError("message too big", 1009)
            mask = self._exact(4) if b1 & 0x80 else None
            data = self._exact(n)
            if mask:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            if op == 0x9:
                self._send(0xA, data)
            elif op == 0xA:
                continue
            elif op == 0x8:
                code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else 1005
                self.close()
                raise WSError(f"closed by the bridge ({code} {data[2:].decode(errors='replace')})", code)
            else:
                parts.append(data)
                size += n
                if size > MAX_MESSAGE:
                    raise WSError("message too big", 1009)
                if b0 & 0x80:
                    return b"".join(parts).decode("utf-8", "replace")

    def close(self) -> None:
        if self.closed:
            return
        try:
            self._send(0x8, struct.pack("!H", 1000))
        except OSError:
            pass
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass


def connect(host: str, port: int, path: str = "/ws", timeout: float = 5.0, tls: bool = False,
            fingerprint: str | None = None) -> Client:
    sock = socket.create_connection((host, port), timeout=timeout)
    if tls:
        sock = tls_context_pinned().wrap_socket(sock, server_hostname=host)
        der = sock.getpeercert(binary_form=True) or b""
        got = hashlib.sha256(der).hexdigest()
        if fingerprint and got != fingerprint.lower():
            sock.close()
            raise WSError(f"the bridge's TLS certificate changed (fingerprint {got[:16]}..., paired with "
                          f"{fingerprint[:16]}...): re-pair if you replaced it on purpose", 4403)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        c = sock.recv(4096)
        if not c:
            raise WSError("the bridge closed the connection during the handshake")
        buf += c
        if len(buf) > 16384:
            raise WSError("handshake too large")
    head, _, rest = buf.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    hdr = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:])}
    if " 101 " not in lines[0] + " " or hdr.get("sec-websocket-accept") != _accept(key):
        sock.close()
        raise WSError(f"not a studio-bridge WebSocket ({lines[0]})")
    sock.settimeout(None)
    return Client(sock, rest)
