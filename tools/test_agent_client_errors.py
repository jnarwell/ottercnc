"""A reply that is not HTTP must not end the MCP server's check-in with Studio.

Once Studio has quit, a connection to its old port can reach something else (or itself, and read its
own request line back): http.client then raises BadStatusLine, which is not an OSError."""
import socket
import threading
import time

import pytest

from agentapi import client as C
from agentapi import mcp_server


@pytest.fixture
def not_http():
    """A port that answers every request with the request itself."""
    s = socket.create_server(("127.0.0.1", 0))
    hits = []

    def serve():
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            with c:
                hits.append(1)
                c.sendall(c.recv(65536))
    threading.Thread(target=serve, daemon=True).start()
    yield s.getsockname()[1], hits
    s.close()


def test_a_reply_that_is_not_http_is_a_studio_error(not_http):
    cl = C.Client(f"http://127.0.0.1:{not_http[0]}", "t")
    with pytest.raises(C.StudioError):
        cl.get("/api/agent", timeout=5)
    with pytest.raises(C.StudioError):
        cl.get_bytes("/api/agent")


def test_a_reply_that_is_not_http_looks_for_the_restarted_studio(not_http, tmp_path, monkeypatch):
    cl = C.Client(f"http://127.0.0.1:{not_http[0]}", "t", data_root=tmp_path)
    asked = []
    monkeypatch.setattr(cl, "_rediscover", lambda: asked.append(1) and False)
    with pytest.raises(C.StudioError):
        cl.get("/api/agent", timeout=5)
    assert asked


def test_the_heartbeat_survives_a_reply_that_is_not_http(not_http):
    port, hits = not_http
    t = mcp_server.start_heartbeat(C.Client(f"http://127.0.0.1:{port}", "t"), every_s=0.02)
    end = time.monotonic() + 5
    while len(hits) < 3 and time.monotonic() < end:
        time.sleep(0.02)
    assert t.is_alive() and len(hits) >= 3
