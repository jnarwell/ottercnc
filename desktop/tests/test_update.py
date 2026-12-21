"""The update check against a local fake feed (127.0.0.1, ephemeral port): newer build -> one
chip in the page; same or older, offline, bad JSON or a foreign page link -> nothing breaks."""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

DESK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESK))

from studio_desktop import core, paths, update  # noqa: E402

CURRENT = {"version": "0.1.0", "build": "40", "commit": "abc", "built": "2026-12-21"}


class Feed:
    """A fake downloads.ottercnc.org serving whatever body the test sets."""

    def __init__(self) -> None:
        self.body: bytes = b"{}"
        self.hits = 0
        feed = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                feed.hits += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(feed.body)

            def log_message(self, *a):
                pass
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.srv.server_address[1]}/latest.json"

    def serve(self, obj) -> None:
        self.body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()


@pytest.fixture()
def feed():
    f = Feed()
    yield f
    f.srv.shutdown()
    f.srv.server_close()


def test_newer_version_is_offered(feed):
    feed.serve({"version": "0.2.0", "build": 41, "page": "https://ottercnc.org/download.html", "notes": "x"})
    u = update.check(CURRENT, feed.url)
    assert u == update.Update("0.2.0", "https://ottercnc.org/download.html", "x") and feed.hits == 1


def test_same_version_newer_build_is_offered(feed):
    feed.serve({"version": "0.1.0", "build": 52})
    assert update.check(CURRENT, feed.url).version == "0.1.0"


@pytest.mark.parametrize("body", [{"version": "0.1.0", "build": 40}, {"version": "0.0.9", "build": 99}])
def test_same_or_older_is_quiet(feed, body):
    feed.serve(body)
    assert update.check(CURRENT, feed.url) is None


@pytest.mark.parametrize("body", [b"not json", b"[1]", json.dumps({"version": "v2-beta"}).encode(),
                                  b"{" + b" " * (update.MAX_FEED_BYTES + 10) + b"}"])
def test_bad_feeds_are_ignored(feed, body):
    feed.serve(body)
    assert update.check(CURRENT, feed.url) is None


def test_offline_is_ignored():
    assert update.check(CURRENT, "http://127.0.0.1:9/latest.json", timeout=1) is None


def test_a_foreign_page_link_falls_back_to_ours(feed):
    feed.serve({"version": "9.0", "page": "https://evil.example/download"})
    assert update.check(CURRENT, feed.url).page == update.DOWNLOAD_PAGE


def test_a_source_run_never_nags(feed):
    feed.serve({"version": "9.0"})
    assert update.check({"version": "0.1.0-dev"}, feed.url) is None


def test_feed_url_env_override():
    assert update.feed_url({}) == "https://www.ottercnc.org/latest.json"
    assert update.feed_url({update.FEED_ENV: "http://127.0.0.1:1/x.json"}) == "http://127.0.0.1:1/x.json"


def test_setting_defaults_on_and_persists(tmp_path):
    assert paths.Settings.load(tmp_path).update_check is True
    paths.Settings(update_check=False).save(tmp_path)
    assert paths.Settings.load(tmp_path).update_check is False


class FakeShell:
    def __init__(self, answers: list | None = None) -> None:
        self.calls: list[core.JsCall] = []
        self.answers = list(answers or [])  # what the page returns, in order (default: True)

    def on_ui(self, fn, *args):
        fn(*args)

    def run_js(self, call, done=None):
        self.calls.append(call)
        if done is not None:
            done(self.answers.pop(0) if self.answers else True, None)


def test_controller_puts_one_chip_in_the_page(feed, tmp_path, monkeypatch):
    monkeypatch.setattr(core.about, "version_info", lambda: CURRENT)
    shell = FakeShell()
    ctl = core.Controller(tmp_path, paths.Settings(), {}, shell=shell)
    feed.serve({"version": "0.3.0", "page": "https://ottercnc.org/download.html"})
    assert ctl.check_for_update(feed.url).version == "0.3.0"
    assert len(shell.calls) == 1 and "updateChip" in shell.calls[0].body
    assert shell.calls[0].args == {"v": "0.3.0", "page": "https://ottercnc.org/download.html"}
    feed.serve({"version": "0.1.0", "build": 40})
    assert ctl.check_for_update(feed.url) is None and len(shell.calls) == 1


def test_bridge_has_the_chip():
    js = (DESK / "studio_desktop" / "bridge.js").read_text()
    assert "updateChip(version, page)" in js and "Update available" in js


def test_chip_retries_until_the_page_takes_it(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CHIP_RETRY_S", 0.01)
    shell = FakeShell(answers=[False, None, True])  # Starting page, still loading, then shown
    ctl = core.Controller(tmp_path, paths.Settings(), {}, shell=shell)
    ctl.show_update_chip(update.Update("0.3.0", update.DOWNLOAD_PAGE, ""))
    import time
    for _ in range(100):
        if len(shell.calls) >= 3:
            break
        time.sleep(0.02)
    time.sleep(0.1)
    assert len(shell.calls) == 3
