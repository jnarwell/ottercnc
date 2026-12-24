"""Finding studio-bridges on the LAN and pairing with one (PROTOCOL.md: discovery, pairing).

  discover()            UDP broadcast "STUDIO-BRIDGE-DISCOVER v1" to port 7782 (every bridge
                        answers with its name/port/version), plus mDNS `_studio-bridge._tcp` when
                        python-zeroconf is installed here; results merged by host:port.
  probe(host, port)     GET /health: is a bridge there, which version, LinuxCNC up?
  pair(host, port, code) POST /pair -> the token (stored by lcnc_machines, never logged).
"""
from __future__ import annotations

import json
import socket
import ssl
import time
import urllib.error
import urllib.request

DISCOVERY_PORT = 7782
DEFAULT_PORT = 7781
MAGIC = b"STUDIO-BRIDGE-DISCOVER v1"
MDNS_TYPE = "_studio-bridge._tcp.local."


class PairError(ValueError):
    pass


def _ctx(tls: bool) -> ssl.SSLContext | None:
    if not tls:
        return None
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname = False
    c.verify_mode = ssl.CERT_NONE  # pinned by fingerprint after pairing (wsock.connect)
    return c


def _url(host: str, port: int, path: str, tls: bool) -> str:
    h = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"{'https' if tls else 'http'}://{h}:{int(port)}{path}"


def bridge_words(host: str, port: int, exc) -> str:
    """Why nothing answered, as one sentence a person can act on (never the socket error itself)."""
    e = str(getattr(exc, "reason", exc))
    if "nodename" in e or "Name or service" in e or "getaddrinfo" in e:
        return f"{host} is not a computer name this computer can find. Type its IP address instead."
    if "refused" in e.lower():
        return (f"The computer at {host} answered, but studio-bridge is not running on port {port}. "
                "Start it on the LinuxCNC computer, then try again.")
    if "timed out" in e or "unreachable" in e.lower() or "No route" in e:
        return f"Nothing answered at {host}. Check the address and that both computers are on the same network."
    return f"No studio-bridge answered at {host}:{port}. Start it on the LinuxCNC computer, then try again."


def probe(host: str, port: int = DEFAULT_PORT, tls: bool = False, timeout: float = 2.0) -> dict:
    try:
        with urllib.request.urlopen(_url(host, port, "/health", tls), timeout=timeout, context=_ctx(tls)) as r:  # noqa: S310
            h = json.loads(r.read(65536))
    except (OSError, ValueError) as exc:
        # one plain sentence a person can act on; the socket's own words stay in "detail" for the log
        return {"ok": False, "host": host, "port": int(port), "detail": str(exc), "error": bridge_words(host, port, exc)}
    if h.get("service") != "studio-bridge":
        return {"ok": False, "host": host, "port": int(port), "error": f"{host}:{port} answers, but it is not a studio-bridge"}
    return {"ok": True, "host": host, "port": int(port), **h}


def _udp(timeout: float, port: int, targets: tuple[str, ...]) -> list[dict]:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.settimeout(0.2)
    out = []
    try:
        for t in targets:
            try:
                s.sendto(MAGIC, (t, port))
            except OSError:
                pass
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data, (ip, _) = s.recvfrom(4096)
            except socket.timeout:
                continue
            try:
                a = json.loads(data)
            except ValueError:
                continue
            if a.get("service") == "studio-bridge":
                out.append({**a, "host": ip, "via": "broadcast"})
    finally:
        s.close()
    return out


def _mdns(timeout: float) -> tuple[list[dict], str | None]:
    try:
        from zeroconf import ServiceBrowser, Zeroconf  # type: ignore
    except ImportError:
        return [], "zeroconf not installed here: UDP broadcast and host:port still work"
    found: list[dict] = []
    zc = Zeroconf()

    class L:
        def add_service(self, zc_, t, name):
            info = zc_.get_service_info(t, name, 1500)
            if info and info.addresses:
                props = {k.decode(): (v.decode() if v else "") for k, v in (info.properties or {}).items()}
                found.append({"service": "studio-bridge", "name": name.split(".")[0], "host": socket.inet_ntoa(info.addresses[0]),
                              "port": info.port, "tls": props.get("tls") == "1", "bridge_version": props.get("v"), "via": "mdns"})

        def update_service(self, *a):
            pass

        def remove_service(self, *a):
            pass
    try:
        ServiceBrowser(zc, MDNS_TYPE, L())
        time.sleep(timeout)
    finally:
        zc.close()
    return found, None


def default_targets() -> tuple[str, ...]:
    """Limited broadcast, this subnet's broadcast (as a /24 guess: some routers and macOS drop
    255.255.255.255), and this computer (a bridge on the same machine as Studio)."""
    out = ["255.255.255.255"]
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # no packet is sent: only picks the outgoing interface
        ip = s.getsockname()[0]
        s.close()
        out.append(ip.rsplit(".", 1)[0] + ".255")
    except OSError:
        pass
    return (*out, "127.0.0.1")


def discover(timeout: float = 1.5, udp_port: int = DISCOVERY_PORT, targets: tuple[str, ...] | None = None,
             mdns: bool = True) -> dict:
    """{"bridges": [...], "notes": [...]}: every bridge that answered, merged by host:port."""
    notes = []
    found = _udp(timeout, udp_port, targets or default_targets())
    if mdns:
        m, note = _mdns(min(timeout, 1.5))
        found += m
        if note:
            notes.append(note)
    merged: dict[str, dict] = {}
    for b in found:  # one bridge answers on every interface it hears: keep one row per bridge
        key = f"{b.get('name') or b['host']}:{b['port']}"
        old = merged.get(key)
        keep_old = old is not None and old["host"].startswith("127.") and not b["host"].startswith("127.")
        merged[key] = {**b, **old} if keep_old else {**(old or {}), **b}
    if not merged:
        notes.append("no bridge answered: is studio-bridge running on the LinuxCNC computer, on the same network? "
                     "Firewalls must pass UDP 7782 (discovery) and TCP 7781; or type its address (host:port).")
    return {"bridges": sorted(merged.values(), key=lambda b: (b.get("name") or "", b["host"])), "notes": notes}


def pair(host: str, port: int, code: str, client: str = "Studio", tls: bool = False, timeout: float = 4.0) -> dict:
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != 6:
        raise PairError("the pairing code has 6 digits (studio-bridge prints it; `studio-bridge pair` makes a new one)")
    req = urllib.request.Request(_url(host, port, "/pair", tls), data=json.dumps({"code": code, "client": client}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx(tls)) as r:  # noqa: S310
            ans = json.loads(r.read(65536))
    except urllib.error.HTTPError as exc:
        try:
            msg = json.loads(exc.read()).get("error")
        except ValueError:
            msg = None
        raise PairError(msg or f"the bridge refused pairing ({exc.code})") from exc
    except OSError as exc:
        raise PairError(f"cannot reach {host}:{port}: {exc}") from exc
    if not ans.get("token"):
        raise PairError("the bridge did not return a token")
    return ans
