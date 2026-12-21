"""A fake ottercnc.org feed and GitHub release on 127.0.0.1 (ephemeral port), for the update tests
and the end-to-end script (e2e_update_mac.py). Serves latest.json, the release files and a
SHA256SUMS written the way the release job writes it (`sha256sum OtterCNC-* > SHA256SUMS`)."""
from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TAG = "v9.9.9+999"


class FakeRelease:
    def __init__(self, version: str = "9.9.9", build: int = 999) -> None:
        self.version, self.build = version, build
        self.files: dict[str, bytes | Path] = {}
        self.sums_override: str | None = None  # serve this SHA256SUMS instead of the true one
        self.feed_override: bytes | None = None
        self.hits: list[str] = []
        rel = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                rel.hits.append(self.path)
                body = rel.body(self.path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(body_len(body)))
                self.end_headers()
                if isinstance(body, Path):
                    with open(body, "rb") as f:
                        while chunk := f.read(1 << 20):
                            self.wfile.write(chunk)
                else:
                    self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.srv.server_address[1]}"

    @property
    def feed_url(self) -> str:
        return f"{self.base}/latest.json"

    def url(self, name: str) -> str:
        return f"{self.base}/releases/download/{TAG}/{name}"

    def add(self, name: str, data: bytes | Path) -> None:
        self.files[name] = data

    def sums(self) -> str:
        if self.sums_override is not None:
            return self.sums_override
        return "".join(f"{sha256(d)}  {n}\n" for n, d in sorted(self.files.items()))

    def feed(self) -> dict:
        files = {n: {"name": n, "url": self.url(n), "size": body_len(d)} for n, d in self.files.items()}
        files["SHA256SUMS"] = {"name": "SHA256SUMS", "url": self.url("SHA256SUMS"), "size": len(self.sums())}
        return {"version": self.version, "build": self.build, "date": "2026-12-21",
                "page": "https://www.ottercnc.org/download.html", "notes": f"OtterCNC {self.version}",
                "sha256sums": self.url("SHA256SUMS"), "files": files}

    def body(self, path: str):
        if path == "/latest.json":
            return self.feed_override if self.feed_override is not None else json.dumps(self.feed()).encode()
        prefix = f"/releases/download/{TAG}/"
        if path.startswith(prefix):
            name = path[len(prefix):]
            if name == "SHA256SUMS":
                return self.sums().encode()
            return self.files.get(name)
        return None

    def close(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()


def body_len(d: bytes | Path) -> int:
    return d.stat().st_size if isinstance(d, Path) else len(d)


def sha256(d: bytes | Path) -> str:
    h = hashlib.sha256()
    if isinstance(d, Path):
        with open(d, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
    else:
        h.update(d)
    return h.hexdigest()
