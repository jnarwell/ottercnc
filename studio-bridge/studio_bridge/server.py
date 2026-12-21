"""The network side: HTTP (health, pairing), WebSocket (the protocol), UDP + mDNS discovery.
Protocol: docs/linuxcnc/PROTOCOL.md (version 1).

Security: every WebSocket session must present a paired token in its `hello`; /health tells
nothing that moves a machine; /local/* answers only on loopback. TLS is optional (--tls-cert,
--tls-key); Studio pins the certificate's fingerprint at pairing. Tokens never travel in URLs.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

from . import DISCOVERY_PORT, MDNS_TYPE, PROTOCOL_MAX, PROTOCOL_MIN, VERSION
from .config import LEVELS, Pairing
from .control import Bridge, Refused
from .wsproto import WebSocket, WSClosed, server_handshake_response

log = logging.getLogger("studio-bridge")
HELLO_TIMEOUT_S = 10.0
DISCOVER_MAGIC = b"STUDIO-BRIDGE-DISCOVER v1"
MAX_BODY = 64 * 1024


def negotiate(client_versions: Any) -> Optional[int]:
    try:
        vs = {int(v) for v in client_versions}
    except (TypeError, ValueError):
        return None
    common = [v for v in vs if PROTOCOL_MIN <= v <= PROTOCOL_MAX]
    return max(common) if common else None


class Session:
    """One authenticated Studio connection."""

    def __init__(self, srv: "BridgeServer", ws: WebSocket, peer: str) -> None:
        self.srv, self.ws, self.peer = srv, ws, peer
        self.level = "watch"
        self.rate = 0.0
        self.last_err = 0
        self.seen_restarts = -1
        self.seen_epoch: Optional[int] = None
        self.id = secrets.token_hex(4)
        self.alive = True

    def send(self, obj: Dict[str, Any]) -> None:
        self.ws.send_text(json.dumps(obj, separators=(",", ":"), default=str))

    def run(self) -> None:
        try:
            if not self._hello():
                return
            threading.Thread(target=self._pump, daemon=True, name=f"tele-{self.id}").start()
            while self.alive:
                self._handle(self.ws.recv_text())
        except (WSClosed, OSError, ValueError) as exc:
            log.info("session %s (%s) ended: %s", self.id, self.peer, exc)
        finally:
            self.alive = False
            self.ws.close()
            self.srv.sessions.discard(self)

    def _hello(self) -> bool:
        self.ws.sock.settimeout(HELLO_TIMEOUT_S)
        try:
            msg = json.loads(self.ws.recv_text())
        except (socket.timeout, ValueError):
            self.send({"type": "error", "code": "bad_hello", "message": "send a hello message first"})
            return False
        self.ws.sock.settimeout(None)
        if msg.get("type") != "hello":
            self.send({"type": "error", "code": "bad_hello", "message": "first message must be type 'hello'"})
            return False
        tok = self.srv.pairing.check(msg.get("token"))
        if tok is None:
            self.send({"type": "error", "code": "auth", "message": "unknown token: pair this Studio again "
                       "(studio-bridge pair on the LinuxCNC computer gives a code)"})
            self.ws.close(4401, "auth")
            return False
        v = negotiate(msg.get("protocol", []))
        if v is None:
            self.send({"type": "error", "code": "version", "message": f"this bridge speaks protocol "
                       f"{PROTOCOL_MIN}..{PROTOCOL_MAX}; Studio offered {msg.get('protocol')}. Update the older side.",
                       "bridge_version": VERSION, "protocol": {"min": PROTOCOL_MIN, "max": PROTOCOL_MAX}})
            self.ws.close(4400, "version")
            return False
        b = self.srv.bridge
        b.poll()
        self.level = b.grant(str(msg.get("level", "watch")) if msg.get("level") in LEVELS else "watch")
        self.send({"type": "welcome", "protocol": v, "bridge_version": VERSION, "session": self.id,
                   "client": tok["client"], "level": self.level, "ceiling": b.ceiling(), "epoch": b.epoch,
                   "machine": b.machine or b.describe_offline(), "version": b.version,
                   "linuxcnc": "up" if b.up else "down", "reason": b.down_reason})
        self.seen_restarts = b.restarts
        self.seen_epoch = b.epoch
        log.info("session %s from %s (%s) at level %s", self.id, self.peer, tok["client"], self.level)
        return True

    def _handle(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except ValueError:
            self.send({"type": "error", "code": "bad_request", "message": "not JSON"})
            return
        t = msg.get("type")
        if t == "subscribe":
            hz = float(msg.get("rate_hz", 10))
            self.rate = min(max(hz, 0.2), float(self.srv.cfg.get("telemetry_max_hz", 50)))
            self.send({"type": "subscribed", "rate_hz": self.rate})
        elif t == "unsubscribe":
            self.rate = 0.0
        elif t == "level":
            want = msg.get("level")
            if want not in LEVELS:
                self.send({"type": "error", "code": "bad_request", "message": f"level must be one of {LEVELS}"})
                return
            self.level = self.srv.bridge.grant(want)
            self.send({"type": "level", "level": self.level, "requested": want, "ceiling": self.srv.bridge.ceiling()})
        elif t == "request":
            if str(msg.get("op")) == "sample":
                threading.Thread(target=self._request, args=(msg,), daemon=True).start()
            else:
                self._request(msg)
        else:
            self.send({"type": "error", "code": "bad_request", "message": f"unknown message type {t!r}"})

    def _request(self, msg: Dict[str, Any]) -> None:
        rid = msg.get("id")
        op = str(msg.get("op", ""))
        args = msg.get("args") or {}
        try:
            res = self.srv.bridge.do(op, args if isinstance(args, dict) else {}, self.level)
            self.send({"type": "reply", "id": rid, "ok": True, "result": res})
            if op not in ("ping", "status", "describe", "errors", "sample"):
                log.info("session %s op %s %s -> ok", self.id, op, args)
        except Refused as exc:
            self.send({"type": "reply", "id": rid, "ok": False, "error": exc.as_dict()})
            log.info("session %s op %s refused: %s", self.id, op, exc.message)
        except (KeyError, TypeError, ValueError) as exc:
            self.send({"type": "reply", "id": rid, "ok": False,
                       "error": {"code": "bad_request", "message": f"bad arguments for {op}: {exc}", "hint": ""}})
        except WSClosed:
            raise
        except Exception as exc:  # noqa: BLE001 - report, never kill the session
            log.exception("op %s failed", op)
            self.send({"type": "reply", "id": rid, "ok": False,
                       "error": {"code": "internal", "message": f"{type(exc).__name__}: {exc}", "hint": "see the bridge log"}})

    def _pump(self) -> None:
        last_ping = time.monotonic()
        while self.alive:
            try:
                if self.rate > 0:
                    b = self.srv.bridge
                    b.poll()
                    if b.restarts != self.seen_restarts and b.up:
                        self.seen_restarts = b.restarts
                        self.level = b.grant(self.level)
                        self.send({"type": "machine", "machine": b.machine, "version": b.version, "epoch": b.epoch,
                                   "level": self.level})
                    if b.epoch != self.seen_epoch:
                        self.seen_epoch = b.epoch
                        if self.level != "watch":  # E-stop, power-off, abort or restart: a person raises it again
                            self.level = "watch"
                            self.send({"type": "level", "level": "watch", "requested": None, "reason": "epoch",
                                       "ceiling": b.ceiling()})
                    frame = b.telemetry(self.last_err)
                    if frame.get("errors"):
                        self.last_err = frame["errors"][-1]["seq"]
                    frame["level"] = self.level
                    self.send(frame)
                if time.monotonic() - last_ping > 10:
                    self.ws.ping()
                    last_ping = time.monotonic()
                time.sleep(1.0 / self.rate if self.rate > 0 else 0.2)
            except (WSClosed, OSError):
                self.alive = False
                return


class BridgeServer:
    def __init__(self, bridge: Bridge, cfg: Dict[str, Any], pairing: Pairing, host: str = "0.0.0.0",
                 port: int = 7781, tls: Optional[ssl.SSLContext] = None, cert_fingerprint: Optional[str] = None) -> None:
        self.bridge, self.cfg, self.pairing = bridge, cfg, pairing
        self.sessions: set = set()
        self.tls, self.fingerprint = tls, cert_fingerprint
        self.name = cfg.get("name") or socket.gethostname()
        srv = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *a: Any) -> None:
                log.debug("http %s " + fmt, self.client_address[0], *a)

            def _json(self, code: int, obj: Any) -> None:
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _local(self) -> bool:
                return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?")[0]
                if path == "/health":
                    self._json(200, srv.health())
                elif path == "/ws":
                    resp = server_handshake_response({k.lower(): v for k, v in self.headers.items()})
                    if resp is None:
                        self._json(400, {"error": "WebSocket upgrade expected"})
                        return
                    self.connection.sendall(resp)
                    ws = WebSocket(self.connection, is_client=False)
                    s = Session(srv, ws, self.client_address[0])
                    srv.sessions.add(s)
                    s.run()
                    self.close_connection = True
                elif path == "/local/pair-code" and self._local():
                    code = srv.pairing.new_code()
                    log.warning("PAIRING CODE %s (valid 10 minutes)", code)
                    self._json(200, {"code": code, **srv.pairing.code_state()})
                else:
                    self._json(404, {"error": "not here"})

            def do_POST(self) -> None:  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                if n > MAX_BODY:
                    self._json(413, {"error": "too large"})
                    return
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    self._json(400, {"error": "JSON body expected"})
                    return
                if self.path == "/pair":
                    try:
                        tok = srv.pairing.pair(str(body.get("code", "")), str(body.get("client", "Studio")))
                    except ValueError as exc:
                        log.warning("pairing refused from %s: %s", self.client_address[0], exc)
                        self._json(403, {"error": str(exc)})
                        return
                    log.warning("paired with %s (%s)", body.get("client"), self.client_address[0])
                    self._json(200, {"token": tok, "bridge_version": VERSION, "name": srv.name,
                                     "protocol": {"min": PROTOCOL_MIN, "max": PROTOCOL_MAX},
                                     "fingerprint": srv.fingerprint})
                else:
                    self._json(404, {"error": "not here"})

        self.httpd = ThreadingHTTPServer((host, port), H)
        self.httpd.daemon_threads = True
        if tls is not None:
            self.httpd.socket = tls.wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_address[1]
        self._udp: Optional[socket.socket] = None
        self._zc: Any = None

    def health(self) -> Dict[str, Any]:
        b = self.bridge
        b.poll()
        return {"ok": True, "service": "studio-bridge", "bridge_version": VERSION, "name": self.name,
                "protocol": {"min": PROTOCOL_MIN, "max": PROTOCOL_MAX}, "tls": self.tls is not None,
                "linuxcnc": {"up": b.up, "version": b.version.get("version"), "series": b.version.get("series"),
                             "reason": b.down_reason},
                "pairing": self.pairing.code_state(), "requires_token": True}

    def announce(self) -> Dict[str, Any]:
        return {"service": "studio-bridge", "name": self.name, "port": self.port, "tls": self.tls is not None,
                "bridge_version": VERSION, "protocol": {"min": PROTOCOL_MIN, "max": PROTOCOL_MAX}}

    # ---- discovery
    def start_discovery(self, udp_port: int = DISCOVERY_PORT, mdns: bool = True) -> Dict[str, Any]:
        out = {"udp": None, "mdns": None}
        try:
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            u.bind(("", udp_port))
            self._udp = u
            threading.Thread(target=self._udp_loop, daemon=True, name="udp-discovery").start()
            out["udp"] = u.getsockname()[1]
        except OSError as exc:
            log.warning("UDP discovery off (port %s): %s", udp_port, exc)
        if mdns:
            out["mdns"] = self._mdns()
        return out

    def _udp_loop(self) -> None:
        while self._udp is not None:
            try:
                data, addr = self._udp.recvfrom(512)
            except OSError:
                return
            if data.strip() == DISCOVER_MAGIC:
                try:
                    self._udp.sendto(json.dumps(self.announce()).encode(), addr)
                except OSError:
                    pass

    def _mdns(self) -> Optional[str]:
        try:
            from zeroconf import ServiceInfo, Zeroconf  # type: ignore
        except ImportError:
            return "zeroconf not installed (pip install zeroconf); UDP discovery and host:port still work"
        try:
            ip = _lan_ip()
            info = ServiceInfo(MDNS_TYPE, f"{self.name}.{MDNS_TYPE}", addresses=[socket.inet_aton(ip)],
                               port=self.port, properties={"v": VERSION, "tls": "1" if self.tls else "0",
                                                           "proto": f"{PROTOCOL_MIN}-{PROTOCOL_MAX}"})
            self._zc = Zeroconf()
            self._zc.register_service(info)
            return f"advertised as {self.name} on {ip}"
        except Exception as exc:  # noqa: BLE001
            return f"mDNS failed: {exc}"

    def serve_forever(self) -> None:
        self.httpd.serve_forever(poll_interval=0.25)

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.serve_forever, daemon=True, name="http")
        t.start()
        return t

    def shutdown(self) -> None:
        for s in list(self.sessions):
            s.alive = False
            s.ws.close(1001, "bridge stopping")
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._udp is not None:
            u, self._udp = self._udp, None
            u.close()
        if self._zc is not None:
            try:
                self._zc.close()
            except Exception:  # noqa: BLE001
                pass


def _lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # TEST-NET: no packet is sent for a UDP connect
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def tls_context(cert: str, key: str) -> tuple:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    with open(cert, "rb") as f:
        pem = f.read().decode()
    der = ssl.PEM_cert_to_DER_cert(pem)
    return ctx, hashlib.sha256(der).hexdigest()
