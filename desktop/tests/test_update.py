"""The update check against a local fake feed (127.0.0.1, ephemeral port): newer build -> an
offer; same or older, offline, bad JSON or a foreign page link -> nothing breaks. Downloads and
the SHA-256 check against a fake release (tests/fake_release.py)."""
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
    assert u == update.Update("0.2.0", "https://ottercnc.org/download.html", "x", 41) and feed.hits == 1
    assert u.asset is None  # no files in this feed: the chip links the download page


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



# ------------------------------------------------------------------ which file, from where
@pytest.mark.parametrize("plat,machine,name", [
    ("darwin", "arm64", "OtterCNC-mac-apple-silicon.dmg"), ("darwin", "x86_64", "OtterCNC-mac-intel.dmg"),
    ("win32", "AMD64", "OtterCNC-windows-x64-Setup.exe"), ("linux", "x86_64", "OtterCNC-linux-x86_64.AppImage"),
    ("linux", "aarch64", None)])
def test_asset_for_this_computer(plat, machine, name):
    assert update.asset_name(plat, machine) == name


GH = "https://github.com/jnarwell/ottercnc/releases/download/v1.0+5/"


def gh_feed(**over):
    f = {"version": "1.0", "build": 5, "sha256sums": GH + "SHA256SUMS",
         "files": {"OtterCNC-mac-apple-silicon.dmg": {"url": GH + "OtterCNC-mac-apple-silicon.dmg", "size": 10}}}
    f.update(over)
    return f


def test_github_release_files_are_picked():
    a, sums = update.pick_asset(gh_feed(), "OtterCNC-mac-apple-silicon.dmg")
    assert a == update.Asset("OtterCNC-mac-apple-silicon.dmg", GH + "OtterCNC-mac-apple-silicon.dmg", 10)
    assert sums == GH + "SHA256SUMS"


def test_sums_fall_back_to_the_files_list():
    f = gh_feed(sha256sums=None)
    f["files"]["SHA256SUMS"] = {"url": GH + "SHA256SUMS"}
    assert update.pick_asset(f, "OtterCNC-mac-apple-silicon.dmg")[1] == GH + "SHA256SUMS"


@pytest.mark.parametrize("feed", [
    gh_feed(sha256sums=None),  # no SHA256SUMS at all: nothing to verify against, no direct install
    gh_feed(sha256sums="https://github.com/jnarwell/ottercnc/releases/download/v0.9+1/SHA256SUMS"),  # other release
    gh_feed(files={"OtterCNC-mac-apple-silicon.dmg": {"url": "https://evil.example/x.dmg"}}),
    gh_feed(files={"OtterCNC-mac-apple-silicon.dmg": {"url": "http://github.com/x/OtterCNC.dmg"}}),
    gh_feed(files={})])
def test_untrusted_or_incomplete_releases_are_not_installable(feed):
    assert update.pick_asset(feed, "OtterCNC-mac-apple-silicon.dmg") == (None, "")


def test_local_files_only_for_a_local_feed():
    local = "http://127.0.0.1:5555/releases/download/t/"
    f = gh_feed(sha256sums=local + "SHA256SUMS",
                files={"A.dmg": {"url": local + "A.dmg", "size": 1}})
    assert update.pick_asset(f, "A.dmg", update.FEED_URL)[0] is None  # the real feed can't point at localhost
    assert update.pick_asset(f, "A.dmg", "http://127.0.0.1:5555/latest.json")[0].url == local + "A.dmg"
    assert update.pick_asset(f, "A.dmg", "http://127.0.0.1:6666/latest.json")[0] is None


def test_parse_sums_formats():
    h = "a" * 64
    text = f"{h}  OtterCNC-mac-intel.dmg\n{'B' * 64} *OtterCNC-windows-x64-Setup.exe\nnot a line\n{'z' * 64}  bad\n"
    assert update.parse_sums(text) == {"OtterCNC-mac-intel.dmg": h, "OtterCNC-windows-x64-Setup.exe": "b" * 64}


# ------------------------------------------------------------------ download and verify (fake release)
from fake_release import FakeRelease  # noqa: E402

ASSET = "OtterCNC-mac-apple-silicon.dmg"


@pytest.fixture()
def rel():
    r = FakeRelease()
    r.add(ASSET, b"new build " * 50_000)
    r.add("OtterCNC-linux-x86_64.AppImage", b"linux")
    yield r
    r.close()


def offered(rel) -> update.Update:
    found, err = update.fetch(CURRENT, rel.feed_url)
    assert err is None and found is not None
    return found._replace(asset=update.pick_asset(rel.feed(), ASSET, rel.feed_url)[0])


def test_download_verifies_against_sha256sums(rel, tmp_path):
    u = offered(rel)
    seen = []
    path = update.fetch_verified(u, tmp_path, CURRENT, lambda g, t: seen.append((g, t)))
    assert path == tmp_path / "updates" / "9.9.9+999" / ASSET
    assert path.read_bytes() == rel.files[ASSET] and seen[-1] == (len(rel.files[ASSET]),) * 2
    assert not list(path.parent.glob("*.part"))


def test_checksum_mismatch_is_refused_and_deleted(rel, tmp_path):
    u = offered(rel)
    rel.sums_override = f"{'0' * 64}  {ASSET}\n"
    with pytest.raises(update.UpdateError, match="checksum mismatch"):
        update.fetch_verified(u, tmp_path, CURRENT)
    assert not [p for p in (tmp_path / "updates").rglob("*") if p.is_file()]


def test_tampered_file_is_refused(rel, tmp_path):
    u = offered(rel)
    true_sums = rel.sums()
    rel.sums_override = true_sums
    rel.files[ASSET] = b"evil build" * 50_000  # same size, other bytes
    with pytest.raises(update.UpdateError, match="checksum mismatch"):
        update.fetch_verified(u, tmp_path, CURRENT)


def test_a_file_missing_from_sha256sums_is_refused(rel, tmp_path):
    u = offered(rel)
    rel.sums_override = f"{'0' * 64}  something-else.dmg\n"
    with pytest.raises(update.UpdateError, match="no line for"):
        update.fetch_verified(u, tmp_path, CURRENT)
    assert not (tmp_path / "updates").exists() or not list((tmp_path / "updates").rglob("*.dmg"))


def test_size_different_from_the_feed_is_refused(rel, tmp_path):
    u = offered(rel)
    u = u._replace(asset=u.asset._replace(size=u.asset.size + 1))
    with pytest.raises(update.UpdateError, match="bytes"):
        update.fetch_verified(u, tmp_path, CURRENT)


def test_no_file_for_this_computer_is_an_error(rel, tmp_path):
    u = offered(rel)._replace(asset=None)
    with pytest.raises(update.UpdateError, match="no file"):
        update.fetch_verified(u, tmp_path, CURRENT)


def test_bridge_has_the_chip_states():
    js = (DESK / "studio_desktop" / "bridge.js").read_text()
    for s in ("Update to ${v}", "Update after this job", "Downloading ${v}", "Update failed",
              "takeUpdateAction", "Update available"):
        assert s in js, s


def test_clear_downloads(tmp_path):
    (tmp_path / "updates" / "1.0+2").mkdir(parents=True)
    (tmp_path / "updates" / "1.0+2" / "x.dmg").write_bytes(b"x")
    (tmp_path / "jobs").mkdir()
    update.clear_downloads(tmp_path)
    assert not (tmp_path / "updates").exists() and (tmp_path / "jobs").exists()


def test_one_dropped_connection_is_tried_again(feed, monkeypatch):
    """Jamie, build 38: a check failed once with a garbled TLS answer and the next one worked."""
    import ssl
    feed.serve({"version": "9.0"})
    real, calls = update._get, []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise ssl.SSLError(1, "[SSL: WRONG_VERSION_NUMBER] wrong version number")
        return real(*a, **k)
    monkeypatch.setattr(update, "_get", flaky)
    monkeypatch.setattr(update, "RETRY_S", 0)
    assert update.check(CURRENT, feed.url).version == "9.0" and len(calls) == 2
