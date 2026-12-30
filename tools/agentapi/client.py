"""Small HTTP client for the Studio API, shared by the CLI and the MCP server. Stdlib only.

Every request carries `X-Studio-Agent: <name>`, so the server treats it as an agent: motion
goes through approvals, never directly.
"""
from __future__ import annotations

import contextlib
import http.client
import json
import os
import threading
import urllib.error
from pathlib import Path
import urllib.parse
import urllib.request
from dataclasses import dataclass

DEFAULT_URL = os.environ.get("STUDIO_URL", "http://localhost:8765")
AGENT_HEADER = "X-Studio-Agent"
TOOL_HEADER = "X-Studio-Tool"   # the MCP tool a request belongs to (studioapi/activity.py shows it)
TIMEOUT_S = 30.0
HEARTBEAT_S = 15.0  # the MCP server checks in this often while its client runs (studioapi.guide)


LIVE_PORT = 8765  # the port the real machine's Studio serves on


DISCOVERY = Path("run") / "studio-url.json"  # under the data root: where a running Studio says it listens


def write_discovery(data_root: Path, port: int, sim: bool) -> Path:
    """Written by the packaged app's server at each launch (its port changes every launch), so an
    MCP server started by an assistant finds it without a pasted STUDIO_URL (audit 2 C10)."""
    p = Path(data_root) / DISCOVERY
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"url": f"http://localhost:{int(port)}", "port": int(port), "sim": bool(sim),
                               "pid": os.getpid()}))
    tmp.replace(p)
    return p


def _alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return True  # an older file without a pid: let the connection decide
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return True
    return True


def discovered_url(data_root: Path) -> str | None:
    """The running Studio's URL, or None when none is running (no file, or the file a Studio
    that quit or crashed left behind)."""
    try:
        d = json.loads((Path(data_root) / DISCOVERY).read_text())
        port = int(d["port"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not _alive(d.get("pid")):
        return None
    return f"http://localhost:{port}" if 0 < port < 65536 else None


def clear_discovery(data_root: Path) -> None:
    """At quit: take the file away if this process wrote it."""
    p = Path(data_root) / DISCOVERY
    try:
        if json.loads(p.read_text()).get("pid") == os.getpid():
            p.unlink()
    except (OSError, ValueError, AttributeError):
        pass


NOT_RUNNING = "OtterCNC is not running: open OtterCNC, then try again"
NO_STUDIO_URL = "http://localhost:9"  # before a Studio is found: refused at once, then looked up again


def target_note(url: str) -> str:
    """One line naming the server, with a warning when it is the live machine's port."""
    u = urllib.parse.urlsplit(url)
    live = (u.port or (443 if u.scheme == "https" else 80)) == LIVE_PORT
    if url == NO_STUDIO_URL:  # a placeholder, not an address: say what it means (hunt 2 polish 10)
        return "OtterCNC when it is running (it was not running when this server started)"
    return (f"OtterCNC at {url}" + (" - WARNING: this is the LIVE machine's port; for practice start "
                                  "`gserve.py --sim --port 8796` and pass --url http://localhost:8796" if live else ""))


def _escaped(path: str) -> str:
    """An id with a space or an accent in it still makes a valid address (an already escaped one is left alone)."""
    return urllib.parse.quote(path, safe="/%?=&:@,;+$!*'()~")


def is_live(url: str) -> bool:
    return (urllib.parse.urlsplit(url).port or 0) == LIVE_PORT


class StudioError(RuntimeError):
    """The server could not be reached, or answered with something that is not JSON."""


@dataclass(frozen=True)
class Reply:
    code: int
    data: object

    @property
    def ok(self) -> bool:
        return 200 <= self.code < 300

    @property
    def missing(self) -> bool:
        return self.code == 404


class Client:
    def __init__(self, url: str = DEFAULT_URL, agent: str | None = None, timeout: float = TIMEOUT_S,
                 data_root: Path | None = None) -> None:
        # data_root: the packaged app's MCP server finds Studio there at each request that fails
        # to connect, so a Studio started (or restarted on a new port) later is still found
        self.data_root = data_root
        u = urllib.parse.urlsplit(url)
        if u.scheme not in ("http", "https") or not u.netloc:
            raise StudioError(f"bad server URL {url!r} (e.g. http://localhost:8765)")
        self.url = url.rstrip("/")
        self.agent = (agent or os.environ.get("STUDIO_AGENT") or "agent")[:80]
        self.timeout = timeout
        self.token = os.environ.get("STUDIO_TOKEN") or ""  # Studio's pairing token (Settings > AI assistant)
        self._tool = threading.local()

    def _tok(self) -> dict:
        h = {"X-Studio-Token": self.token} if self.token else {}
        tool = getattr(self._tool, "name", None)
        return {**h, TOOL_HEADER: tool} if tool else h

    @contextlib.contextmanager
    def tool_scope(self, name: str):
        """Requests made inside carry the tool's name (per thread: the heartbeat thread has none)."""
        prev = getattr(self._tool, "name", None)
        self._tool.name = name
        try:
            yield
        finally:
            self._tool.name = prev

    def _rediscover(self) -> bool:
        if self.data_root is None:
            return False
        url = discovered_url(self.data_root)
        if url and url != self.url:
            self.url = url
            return True
        return False

    def _req(self, method: str, path: str, body=None, query: dict | None = None, timeout: float | None = None,
             _retry: bool = True) -> Reply:
        q = {k: v for k, v in (query or {}).items() if v is not None}
        url = self.url + _escaped(path) + (("?" + urllib.parse.urlencode(q)) if q else "")
        data = None
        headers = {AGENT_HEADER: self.agent, "Accept": "application/json", **self._tok()}
        if method in ("POST", "PUT"):
            data = json.dumps(body if body is not None else {}).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return Reply(r.status, self._decode(r.read(), r.headers.get("Content-Type", "")))
        except urllib.error.HTTPError as e:
            return Reply(e.code, self._decode(e.read(), e.headers.get("Content-Type", "") if e.headers else ""))
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            if _retry and self._rediscover():
                return self._req(method, path, body, query, timeout, _retry=False)
            if self.data_root is not None and discovered_url(self.data_root) is None:
                raise StudioError(NOT_RUNNING) from e
            raise StudioError(f"cannot reach Studio at {self.url}: {getattr(e, 'reason', e)}") from e

    @staticmethod
    def _decode(raw: bytes, ctype: str):
        if "json" in ctype:
            try:
                return json.loads(raw or b"null")
            except ValueError as exc:
                raise StudioError("server sent bad JSON") from exc
        return {"content_type": ctype, "bytes": len(raw)}

    def get(self, path: str, timeout: float | None = None, **query) -> Reply:
        return self._req("GET", path, query=query, timeout=timeout)

    def post(self, path: str, body=None, timeout: float | None = None) -> Reply:
        return self._req("POST", path, body=body, timeout=timeout)

    def put(self, path: str, body=None, timeout: float | None = None) -> Reply:
        return self._req("PUT", path, body=body, timeout=timeout)

    def delete(self, path: str, timeout: float | None = None) -> Reply:
        return self._req("DELETE", path, timeout=timeout)

    def get_bytes(self, path: str) -> tuple[int, bytes, str]:
        req = urllib.request.Request(self.url + _escaped(path), headers={AGENT_HEADER: self.agent, **self._tok()})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status, r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers.get("Content-Type", "") if e.headers else ""
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            raise StudioError(f"cannot reach Studio at {self.url}: {getattr(e, 'reason', e)}") from e

    # ---- approvals
    def request_approval(self, action: str, params: dict, reason: str | None = None,
                         ttl_s: float | None = None) -> Reply:
        body = {"action": action, "params": params or {}}
        if reason:
            body["reason"] = reason
        if ttl_s is not None:
            body["ttl_s"] = ttl_s
        return self.post("/api/approvals", body)

    def wait_approval(self, aid: str, total_s: float, on_tick=None) -> Reply:
        """Long-poll until the approval leaves pending/executing or total_s passes."""
        import time

        end = time.monotonic() + total_s
        r = self.get(f"/api/approvals/{aid}")
        while r.ok and r.data.get("status") in ("pending", "approved", "executing"):
            left = end - time.monotonic()
            if left <= 0:
                break
            if on_tick:
                on_tick(r.data)
            w = min(left, 25.0)
            r = self.get(f"/api/approvals/{aid}", timeout=w + 10, wait=f"{w:.1f}")
        return r
