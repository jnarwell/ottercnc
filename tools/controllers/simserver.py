"""Serve a FirmwareSim over telnet-style TCP or a WebSocket, on 127.0.0.1 only, so the network
transports are tested end to end without hardware. Ports: 8800-8809 (the range set aside
for sim servers in this repo); refuses anything else.

The WebSocket side behaves like FluidNC's WebUI channel: control text frames on connect
("currentID:0", "CURRENT_ID:0"), controller output in binary frames, deliberately cut into
`chunk`-byte pieces so line reassembly is exercised.
"""
from __future__ import annotations

import socket
import threading

from controllers.transports import ws_accept, ws_frame, ws_read_frame

PORTS = range(8800, 8810)


class SimServer:
    def __init__(self, sim, port: int, kind: str = "telnet", chunk: int = 7) -> None:
        if port not in PORTS:
            raise ValueError(f"sim servers use ports 8800-8809, not {port}")
        if kind not in ("telnet", "websocket"):
            raise ValueError(kind)
        self.sim, self.port, self.kind, self.chunk = sim, port, kind, chunk
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", port))
        self.srv.listen(1)
        self._stop = threading.Event()
        self.conn: socket.socket | None = None
        self._t = threading.Thread(target=self._serve, daemon=True)
        self._t.start()

    def _serve(self) -> None:
        self.srv.settimeout(0.1)
        while not self._stop.is_set():
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.conn = conn
            try:
                if self.kind == "websocket":
                    self._ws_handshake(conn)
                threading.Thread(target=self._uplink, args=(conn,), daemon=True).start()
                self._downlink(conn)
            except OSError:
                pass
            finally:
                conn.close()

    def _ws_handshake(self, conn: socket.socket) -> None:
        req = b""
        while b"\r\n\r\n" not in req:
            req += conn.recv(1024)
        key = next(ln.split(b":", 1)[1].strip().decode() for ln in req.split(b"\r\n")
                   if ln.lower().startswith(b"sec-websocket-key"))
        conn.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Accept: {ws_accept(key)}\r\n\r\n").encode())
        for msg in (b"currentID:0", b"CURRENT_ID:0"):
            conn.sendall(ws_frame(msg, 0x1, mask=False))

    def _uplink(self, conn: socket.socket) -> None:
        def exact(n: int) -> bytes:
            out = b""
            while len(out) < n:
                c = conn.recv(n - len(out))
                if not c:
                    raise OSError("closed")
                out += c
            return out
        try:
            while not self._stop.is_set():
                if self.kind == "telnet":
                    data = conn.recv(4096)
                    if not data:
                        return
                else:
                    op, data = ws_read_frame(exact)
                    if op == 0x8:
                        return
                    if op == 0x1 and data.startswith(b"PING:"):
                        conn.sendall(ws_frame(b"PING:60000:60000", 0x1, mask=False))
                        continue
                self.sim.write(data)
        except OSError:
            return

    def _downlink(self, conn: socket.socket) -> None:
        while not self._stop.is_set():
            line = self.sim.readline()
            if not line:
                continue
            if self.kind == "telnet":
                conn.sendall(line)
            else:
                for i in range(0, len(line), self.chunk):
                    conn.sendall(ws_frame(line[i:i + self.chunk], 0x2, mask=False))

    def close(self) -> None:
        self._stop.set()
        try:
            if self.conn is not None:
                self.conn.close()
        finally:
            self.srv.close()
            self._t.join(timeout=2)
