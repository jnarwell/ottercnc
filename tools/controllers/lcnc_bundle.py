"""Share the studio-bridge installer on the LAN for a while, so the LinuxCNC computer needs one line:

  python -m controllers.lcnc_bundle            (from tools/; serves for 30 minutes on port 8848)
  -> on the LinuxCNC computer:  curl -fsSL http://<this-ip>:8848/install.sh | sh

Serves exactly two files, read-only: install.sh (with this address filled in) and
studio-bridge.tar.gz (the bridge without its tests). Nothing secret is in either: pairing happens
afterwards, with the code the bridge prints. Stops by itself after --minutes.
"""
from __future__ import annotations

import argparse
import io
import socket
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[2] / "studio-bridge"
DEFAULT_PORT = 8848
SKIP = ("__pycache__", ".pytest_cache", "tests", "integration")


def build_tarball(src: Path = BRIDGE_DIR) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for p in sorted(src.rglob("*")):
            rel = p.relative_to(src)
            if any(part in SKIP or part.endswith(".pyc") for part in rel.parts) or not p.is_file():
                continue
            tar.add(str(p), arcname=f"studio-bridge/{rel.as_posix()}")
    return buf.getvalue()


def render_install(base_url: str, src: Path = BRIDGE_DIR) -> bytes:
    text = (src / "install.sh").read_text()
    marker = 'BASE="${STUDIO_BRIDGE_URL:-}"'
    if marker not in text:
        raise RuntimeError("install.sh changed: cannot fill in the bundle address")
    return text.replace(marker, f'BASE="${{STUDIO_BRIDGE_URL:-{base_url}}}"').encode()


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # picks the outgoing interface; sends nothing
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def make_server(host: str, port: int, advertise: str | None = None) -> ThreadingHTTPServer:
    tgz = build_tarball()
    holder: dict[str, bytes] = {}

    class H(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            body = {"/install.sh": holder.get("sh"), "/studio-bridge.tar.gz": tgz}.get(self.path.split("?")[0])
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/x-shellscript" if self.path.endswith(".sh") else "application/gzip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args) -> None:
            print(f"  {self.client_address[0]} {fmt % args}")

    srv = ThreadingHTTPServer((host, port), H)
    holder["sh"] = render_install(f"http://{advertise or lan_ip()}:{srv.server_address[1]}")
    return srv


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--host", default="0.0.0.0", help="address to listen on (default: every interface)")
    ap.add_argument("--minutes", type=float, default=30.0)
    a = ap.parse_args(argv)
    srv = make_server(a.host, a.port, None if a.host in ("0.0.0.0", "") else a.host)
    url = f"http://{lan_ip() if a.host in ('0.0.0.0', '') else a.host}:{srv.server_address[1]}"
    print(f"Sharing the studio-bridge installer for {a.minutes:g} minutes. On the LinuxCNC computer run:\n\n"
          f"    curl -fsSL {url}/install.sh | sh\n\n(add `-s -- --service` after `sh` to start it at login). Ctrl+C stops.")
    t = threading.Timer(a.minutes * 60, srv.shutdown)
    t.daemon = True
    t.start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    srv.server_close()
    time.sleep(0.1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
